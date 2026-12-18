// SPDX-License-Identifier: MIT
//! 从磁盘上的 PE 文件解析导出函数 RVA，供宿主远程调用防护导出使用。

use std::ffi::OsString;
use std::os::windows::ffi::OsStringExt;

const IMAGE_SCN_MEM_EXECUTE: u32 = 0x2000_0000;

fn read_u16(data: &[u8], offset: usize) -> Option<u16> {
    let bytes = data.get(offset..offset + 2)?;
    Some(u16::from_le_bytes([bytes[0], bytes[1]]))
}

fn read_u32(data: &[u8], offset: usize) -> Option<u32> {
    let bytes = data.get(offset..offset + 4)?;
    Some(u32::from_le_bytes([bytes[0], bytes[1], bytes[2], bytes[3]]))
}

struct Section {
    virtual_address: u32,
    virtual_size: u32,
    raw_size: u32,
    raw_offset: u32,
    characteristics: u32,
}

fn parse_sections(data: &[u8]) -> Option<(Vec<Section>, usize)> {
    let pe_offset = read_u32(data, 0x3C)? as usize;
    if data.get(pe_offset..pe_offset + 4)? != b"PE\0\0" {
        return None;
    }
    let section_count = read_u16(data, pe_offset + 6)? as usize;
    let optional_size = read_u16(data, pe_offset + 20)? as usize;
    let optional_header = pe_offset + 24;
    let table = optional_header.checked_add(optional_size)?;
    if table.checked_add(section_count.checked_mul(40)?)? > data.len() {
        return None;
    }
    let mut sections = Vec::with_capacity(section_count);
    for index in 0..section_count {
        let entry = table + index * 40;
        sections.push(Section {
            virtual_size: read_u32(data, entry + 8)?,
            virtual_address: read_u32(data, entry + 12)?,
            raw_size: read_u32(data, entry + 16)?,
            raw_offset: read_u32(data, entry + 20)?,
            characteristics: read_u32(data, entry + 36)?,
        });
    }
    Some((sections, optional_header))
}

fn rva_to_offset(data: &[u8], sections: &[Section], rva: u32) -> Option<(usize, u32)> {
    for section in sections {
        let span = section.virtual_size.max(section.raw_size);
        if rva < section.virtual_address || rva - section.virtual_address >= span {
            continue;
        }
        let offset =
            section.raw_offset as usize + (rva - section.virtual_address) as usize;
        if offset >= data.len() {
            return None;
        }
        return Some((offset, section.characteristics));
    }
    None
}

/// 读取磁盘上的 PE 文件并返回指定导出函数的 RVA。
pub fn export_rva(data: &[u8], name: &str) -> Option<u32> {
    let (sections, optional_header) = parse_sections(data)?;
    let magic = read_u16(data, optional_header)?;
    let directory = optional_header
        + match magic {
            0x20B => 112,
            0x10B => 96,
            _ => return None,
        };
    let export_rva = read_u32(data, directory)?;
    if export_rva == 0 {
        return None;
    }
    let (export_offset, _) = rva_to_offset(data, &sections, export_rva)?;
    let mut fields = [0u32; 5];
    for (index, field) in fields.iter_mut().enumerate() {
        *field = read_u32(data, export_offset + 20 + index * 4)?;
    }
    let function_count = fields[0];
    let name_count = fields[1];
    let (functions_file, _) = rva_to_offset(data, &sections, fields[2])?;
    let (names_file, _) = rva_to_offset(data, &sections, fields[3])?;
    let (ordinals_file, _) = rva_to_offset(data, &sections, fields[4])?;
    for index in 0..name_count as usize {
        let item_rva = read_u32(data, names_file + index * 4)?;
        let (item_offset, _) = rva_to_offset(data, &sections, item_rva)?;
        let bytes = &data[item_offset..];
        let length = bytes
            .iter()
            .position(|&value| value == 0)
            .unwrap_or(bytes.len());
        if length == bytes.len() {
            continue;
        }
        let Ok(candidate) = std::str::from_utf8(&bytes[..length]) else {
            continue;
        };
        if candidate != name {
            continue;
        }
        let ordinal = read_u16(data, ordinals_file + index * 2)?;
        if ordinal as u32 >= function_count {
            return None;
        }
        let function_rva = read_u32(data, functions_file + ordinal as usize * 4)?;
        let (_, characteristics) = rva_to_offset(data, &sections, function_rva)?;
        if characteristics & IMAGE_SCN_MEM_EXECUTE == 0 {
            return None;
        }
        return Some(function_rva);
    }
    None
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
