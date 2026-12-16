#include "stdafx.h"
#include "PathHelper.h"

#include <shlwapi.h>

std::wstring Path::GetFileName(const std::wstring& path)
{
    const size_t separator = path.find_last_of(L"\\/:");
    if (separator == std::wstring::npos)
        return path;
    return path.substr(separator + 1);
}

bool Path::Exists(const std::wstring& path)
{
    if (path.empty())
        return false;
    return PathFileExistsW(path.c_str()) != FALSE;
}
