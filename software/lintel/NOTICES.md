# Lintel distribution contents

The One OS, Brick, Lintel and the Brick client carry the project’s [MIT licence](https://github.com/atritheone/TheOneOS/blob/main/LICENCE.md). Third-party components retain their own licences. The installer includes the following dependencies.

| Component | Source or notice |
| --- | --- |
| Fira Code 6.2 | [Project](https://github.com/tonsky/FiraCode) and [SIL Open Font License 1.1](https://github.com/atritheone/TheOneOS/blob/main/software/lintel/windows/FiraCode-OFL.txt) |
| CPython 3.14.7 | [Python source and licences](https://www.python.org/downloads/source/) and `/the one/software/python/lib/python3.14/LICENSE.txt` |
| Pillow | [Pillow](https://github.com/python-pillow/Pillow) and its bundled library notices in `/the one/catalogue/image/pillow-12.3.0.dist-info/licenses/LICENSE` |
| freetype-py and pyroute2 | Their respective `.dist-info` directories under `/the one/software/python/lib/python3.14/site-packages` |
| pip | [pip](https://github.com/pypa/pip) and licences inside the wheel under `/the one/build/python` |
| patchelf 0.18.0 | [Source and GPL text](https://github.com/NixOS/patchelf/tree/0.18.0), relocated for The One OS |
| Native runtime | [glibc](https://www.gnu.org/software/libc/), [GCC runtime](https://gcc.gnu.org/), [OpenSSL](https://openssl-library.org/), [libffi](https://github.com/libffi/libffi), [SQLite](https://www.sqlite.org/), [bzip2](https://sourceware.org/bzip2/), [XZ Utils](https://tukaani.org/xz/), [zlib](https://zlib.net/) and [Zstandard](https://github.com/facebook/zstd) |
| Time zones | [IANA time zone database](https://www.iana.org/time-zones) |

The installer places `LICENCE.md` and `FiraCode-OFL.txt` beside this file. The WSL kernel and Windows Terminal are supplied by Windows independently. Use `LintelSetup.exe --extract new-folder` to inspect the payload without registering a distribution. Paths above are relative to `os/` inside `lintel.tar`.

The repository records the runtime digests in `software/lintel/runtime.json`, `source/python/locks/release.json` and `source/build software/python/tools.json`. The native library lock in `source/python/locks/native-catalogue.json` identifies older recovered files whose original package versions were not recorded.
