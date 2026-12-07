# 源码提供说明（GPL / LGPL 合规）

本项目以 **GPL-3.0-or-later** 发布（见根目录 `LICENSE`）。
发布包中的部分第三方组件使用 GPL / LGPL 许可证，因此随包提供对应的
**完整源码**或**书面的源码获取承诺**。本说明是 [`LICENSE`](LICENSE) 和
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) 的补充。

## 1. 发布包内已直接附带的源码

以下源码归档位于发布包的 `source/` 目录（仓库内位于 `vendor/source/`），
均为上游发布的**未修改源码包**，包内包含上游的构建脚本与许可证文本：

| 组件 | 版本 | 源码文件 | 上游地址 |
|---|---|---|---|
| Gifsicle | 1.93 | `source/gifsicle-1.93.tar.gz` | <https://github.com/kohler/gifsicle/tree/v1.93> |
| x265 | 4.3（commit `e9b8812`） | `source/x265-4.3.tar.gz` | <https://github.com/Multicorewareinc/x265/tree/4.3> |
| libheif | 1.23.7 | `source/libheif-1.23.7.tar.gz` | <https://github.com/strukturag/libheif/tree/v1.23.7> |
| libde265 | 1.1.3 | `source/libde265-1.1.3.tar.gz` | <https://github.com/strukturag/libde265/tree/v1.1.3> |

这些组件的编译方式以上游包内说明为准（Gifsicle：`./configure && make`；
x265：CMake；libheif / libde265：CMake）。Windows 构建使用上游默认选项，
未修改上游源码。

`x265` 与 `gifsicle` 通过独立进程或动态库使用；本项目自身代码同样以
GPL-3.0-or-later 发布，源码即本仓库全部内容（`src/`、`main.py`、`build.spec`、
`scripts/`、`tests/`）。

## 2. LGPL 组件的源码与可替换性

以下 LGPL 组件以**动态链接**方式随包分发，发布目录保留独立 DLL，用户可以
自行替换为自己编译的版本：

| 组件 | 版本 | 源码地址 |
|---|---|---|
| Qt 6 | 6.12.1 | <https://download.qt.io/official_releases/qt/6.12/6.12.1/submodules/> |
| PySide6 | 6.12.1 | <https://download.qt.io/official_releases/QtForPython/pyside6/PySide6-6.12.1-src/> |
| shiboken6 | 6.12.1 | 同上（`pyside-setup` 源码包） |
| libheif | 1.23.7 | 发布包 `source/libheif-1.23.7.tar.gz` |
| libde265 | 1.1.3 | 发布包 `source/libde265-1.1.3.tar.gz` |

发布目录 `_internal/PySide6/` 与各 `*.dll` 均为独立文件；用户可替换这些
动态库并重新运行程序，无需修改本项目代码。LGPL-3.0 全文见
`licenses/LGPL-3.0.txt`。

## 3. 书面源码提供承诺

对于任何因分发本软件而需要提供 Corresponding Source 的 GPL/LGPL 组件，
**自本版本发布之日起 3 年内**，任何收到本软件的个人或组织都可以通过
本项目仓库的 Issue 页面提出请求，维护者将免费提供对应源码的完整副本
（或与本发布包等价的网络获取方式）。该承诺不可撤销。

仓库地址以 `README.md` 顶部/发布页所示为准。请求时请注明：

- 本软件版本号（见 `pyproject.toml`）；
- 需要源码的组件名称与版本（见 `THIRD_PARTY_NOTICES.md`）。

## 4. 其他组件

BSD / MIT / Apache-2.0 / PSF 等许可证不要求随二进制提供源码，但要求保留
版权声明与许可证文本。对应文本已放在 `licenses/`，出处见
[`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md)。

## 5. 校验

源码归档的 SHA-256 记录在 `vendor/SHA256SUMS`（发布包内为
`source/SHA256SUMS`）。校验示例：

```powershell
Get-FileHash source\gifsicle-1.93.tar.gz -Algorithm SHA256
```

如发现源码归档与 `SHA256SUMS` 不一致，请勿使用该发布包，并通过 Issue 联系维护者。
