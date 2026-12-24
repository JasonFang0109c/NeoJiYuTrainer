// SPDX-License-Identifier: MIT
//! 从 PE 文件或已映射映像解析导出函数 RVA，保留原有错误分类。

use std::ffi::OsString;
use std::os::windows::ffi::OsStringExt;

const ERROR_INVALID_MZ_FILE: i32 = 1;
const ERROR_INVALID_MZ_MAPPED: i32 = 2;
const ERROR_INVALID_PE_SIGNATURE: i32 = 3;
const ERROR_NO_EXPORT: i32 = 4;
const ERROR_RVA_NOT_IN_SECTION: i32 = 5;
const ERROR_EXPORT_OUT_OF_IMAGE: i32 = 6;
const ERROR_EXPORT_NOT_FOUND: i32 = 7;
const ERROR_MALFORMED: i32 = 8;

fn read_u16(data: &[u8], offset: usize) -> Result<u16, i32> {
    let bytes = data.get(offset..offset + 2).ok_or(ERROR_MALFORMED)?;
    Ok(u16::from_le_bytes([bytes[0], bytes[1]]))
}

fn read_u32(data: &[u8], offset: usize) -> Result<u32, i32> {
    let bytes = data.get(offset..offset + 4).ok_or(ERROR_MALFORMED)?;
    Ok(u32::from_le_bytes([bytes[0], bytes[1], bytes[2], bytes[3]]))
}

struct FileSection {
    virtual_size: u32,
    virtual_address: u32,
    raw_size: u32,
    raw_pointer: u32,
}

fn parse_file_sections(
    data: &[u8],
    coff: usize,
    optional: usize,
) -> Result<Vec<FileSection>, i32> {
    let section_count = read_u16(data, coff + 2)? as usize;
    let optional_size = read_u16(data, coff + 16)? as usize;
    let table = optional.checked_add(optional_size).ok_or(ERROR_MALFORMED)?;
    let mut sections = Vec::with_capacity(section_count.min(1024));
    if section_count > 1024 {
        return Err(ERROR_MALFORMED);
    }
    for index in 0..section_count {
        let base = table
            .checked_add(index.checked_mul(40).ok_or(ERROR_MALFORMED)?)
            .ok_or(ERROR_MALFORMED)?;
        sections.push(FileSection {
            virtual_size: read_u32(data, base + 8)?,
            virtual_address: read_u32(data, base + 12)?,
            raw_size: read_u32(data, base + 16)?,
            raw_pointer: read_u32(data, base + 20)?,
        });
    }
    Ok(sections)
}

fn file_to_offset(sections: &[FileSection], rva: u32) -> Result<usize, i32> {
    for section in sections {
        let span = u64::from(section.virtual_size.max(section.raw_size));
        if rva < section.virtual_address
            || u64::from(rva - section.virtual_address) >= span
        {
            continue;
        }
        let offset =
            u64::from(section.raw_pointer) + u64::from(rva - section.virtual_address);
        return usize::try_from(offset).map_err(|_| ERROR_RVA_NOT_IN_SECTION);
    }
    Err(ERROR_RVA_NOT_IN_SECTION)
}

fn export_rva_file(data: &[u8], name: &str) -> Result<u32, i32> {
    if data.len() < 0x40 || data.get(..2) != Some(b"MZ") {
        return Err(ERROR_INVALID_MZ_FILE);
    }
    let pe_offset = read_u32(data, 0x3C)? as usize;
    if data.get(pe_offset..pe_offset + 4) != Some(b"PE\0\0") {
        return Err(ERROR_INVALID_PE_SIGNATURE);
    }
    let coff = pe_offset.checked_add(4).ok_or(ERROR_MALFORMED)?;
    let optional = coff.checked_add(20).ok_or(ERROR_MALFORMED)?;
    let magic = read_u16(data, optional)?;
    let directory = optional
        .checked_add(if magic == 0x10B { 96 } else { 112 })
        .ok_or(ERROR_MALFORMED)?;
    let export_address = read_u32(data, directory)?;
    if export_address == 0 {
        return Err(ERROR_NO_EXPORT);
    }
    let sections = parse_file_sections(data, coff, optional)?;
    let export_offset = file_to_offset(&sections, export_address)?;
    let name_count = read_u32(data, export_offset + 24)?;
    let names = file_to_offset(&sections, read_u32(data, export_offset + 32)?)?;
    let ordinals = file_to_offset(&sections, read_u32(data, export_offset + 36)?)?;
    let functions = file_to_offset(&sections, read_u32(data, export_offset + 28)?)?;
    if name_count > 1_000_000 {
        return Err(ERROR_MALFORMED);
    }
    for index in 0..name_count as usize {
        let name_rva = read_u32(data, names + index * 4)?;
        let name_offset = file_to_offset(&sections, name_rva)?;
        let tail = data.get(name_offset..).ok_or(ERROR_MALFORMED)?;
        let Some(length) = tail.iter().position(|&value| value == 0) else {
            return Err(ERROR_MALFORMED);
        };
        if &tail[..length] != name.as_bytes() {
            continue;
        }
        let ordinal = read_u16(data, ordinals + index * 2)? as usize;
        return read_u32(data, functions + ordinal * 4);
    }
    Err(ERROR_EXPORT_NOT_FOUND)
}

fn export_rva_mapped(data: &[u8], name: &str) -> Result<u32, i32> {
    if data.len() < 0x40 || data.get(..2) != Some(b"MZ") {
        return Err(ERROR_INVALID_MZ_MAPPED);
    }
    let pe_offset = read_u32(data, 0x3C)? as usize;
    if data.get(pe_offset..pe_offset + 4) != Some(b"PE\0\0") {
        return Err(ERROR_INVALID_PE_SIGNATURE);
    }
    let coff = pe_offset.checked_add(4).ok_or(ERROR_MALFORMED)?;
    let optional = coff.checked_add(20).ok_or(ERROR_MALFORMED)?;
    let magic = read_u16(data, optional)?;
    let directory = optional
        .checked_add(if magic == 0x10B { 96 } else { 112 })
        .ok_or(ERROR_MALFORMED)?;
    let export_address = read_u32(data, directory)?;
    if export_address == 0 {
        return Err(ERROR_NO_EXPORT);
    }
    let export = export_address as usize;
    if export.checked_add(40).is_none_or(|end| end > data.len()) {
        return Err(ERROR_EXPORT_OUT_OF_IMAGE);
    }
    let name_count = read_u32(data, export + 24)?;
    let names = read_u32(data, export + 32)? as usize;
    let ordinals = read_u32(data, export + 36)? as usize;
    let functions = read_u32(data, export + 28)? as usize;
    if name_count > 1_000_000 {
        return Err(ERROR_MALFORMED);
    }
    for index in 0..name_count as usize {
        let name_rva = read_u32(data, names + index * 4)? as usize;
        let Some(tail) = data.get(name_rva..) else {
            continue;
        };
        let Some(length) = tail.iter().position(|&value| value == 0) else {
            continue;
        };
        if &tail[..length] != name.as_bytes() {
            continue;
        }
        let ordinal = read_u16(data, ordinals + index * 2)? as usize;
        return read_u32(data, functions + ordinal * 4);
    }
    Err(ERROR_EXPORT_NOT_FOUND)
}

/// 解析导出 RVA，返回 0 或错误分类。
pub fn export_rva(data: &[u8], name: &str, mapped: bool) -> Result<u32, i32> {
    if mapped {
        export_rva_mapped(data, name)
    } else {
        export_rva_file(data, name)
    }
}

/// 读取宽字符路径指向的磁盘文件；空路径、过大文件或读取失败返回 `None`。
pub fn read_whole_file(path: &[u16]) -> Option<Vec<u8>> {
    let end = path
        .iter()
        .position(|&value| value == 0)
        .unwrap_or(path.len());
    if end == 0 {
        return None;
    }
    let path_buf = std::path::PathBuf::from(OsString::from_wide(&path[..end]));
    let size = std::fs::metadata(&path_buf).ok()?.len();
    if size == 0 || size > 64 * 1024 * 1024 {
        return None;
    }
    let data = std::fs::read(&path_buf).ok()?;
    (data.len() as u64 == size).then_some(data)
}
