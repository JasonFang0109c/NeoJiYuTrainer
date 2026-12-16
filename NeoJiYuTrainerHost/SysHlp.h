#pragma once
#include "stdafx.h"

#define PRINT_LAST_ERROR_STR SysHlp::ConvertLasyErrorToString(), GetLastError()

class SysHlp
{
public:
    static LPCWSTR ConvertErrorCodeToString(DWORD ErrorCode);
    static LPCWSTR ConvertLasyErrorToString();
    static bool Is64BitOS();
    static bool RunApplication(LPCWSTR path, LPCWSTR cmd);
    static bool HotKeyCtlToKeyCode(int code, UINT* outModf, UINT* outVk);
};
