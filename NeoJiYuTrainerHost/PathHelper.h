#pragma once
#include "stdafx.h"
#include <string>

// 上游 PathHelper 的大部分重载没有调用方且包含已知边界错误；本项目只保留
// 实际用于定位学生端主程序的取文件名与存在性判断。
class EXPORT Path
{
public:
    static std::wstring GetFileName(const std::wstring& path);
    static bool Exists(const std::wstring& path);
};
