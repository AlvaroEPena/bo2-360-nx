# Unattended Windows build

A launcher can build and start the Windows game with no mouse and no keyboard. One command takes the folder with the
player's game files, fetches every tool the PC lacks into the kit's own folder, builds, and writes a result file
that says where the programs are and how to start them.

The kit's interactive files (`Build bo2-360-nx.bat`, `Extract game files.bat`) work as before. This page describes
the second way in.

**Status: nothing on this page has run against a real build yet.** The code is checked for syntax, and its own
functions (argument handling, archive unpacking, detection, package selection, the result file) are checked with
made-up inputs. The downloads, the unpacking of the real archives, the build with fetched tools and the start of the
finished game are untested.

## The command

```
"Unattended build.cmd" --game-files "D:\dumps\Black Ops II"
```

`Unattended build.cmd` is at the kit's root, beside `Build bo2-360-nx.bat`. It finds a Python 3.11 or later; when
none is installed it downloads Python's embeddable package from python.org into `tools\`, checks its SHA-256, and
uses that. Then it runs `unattended.py`, which runs `source/tools/install/unattended_build.py`. A launcher that has
its own Python can run `unattended.py` directly with the same options.

It reads no input. Standard input is the null device for it and for every tool it starts. It opens no window of its
own. A launcher that starts it hidden should start it with a hidden console (`CREATE_NO_WINDOW`), which the tools it
starts then share.

| Option | Meaning |
|---|---|
| `--game-files FOLDER` | A folder with the game (the Xbox 360 disc image or the folder extracted from it), Title Update 18 and the DLC, in any layout. Repeat it for several folders. Default: `Game Files` in the kit. |
| `--out FOLDER` | Where the finished game goes: `<out>\windows\bo2zm`. Default: `build` in the kit. |
| `--work FOLDER` | Where the build works. The path must have no spaces. Default: `work` in the kit. A path with spaces is replaced by its Windows short name; when Windows has none, the run ends with exit code 2. The build never picks a folder at the root of a drive. |
| `--modes M` | `zm` (Zombies), `mp` (Multiplayer), `cp` (Campaign), comma-separated. Default: `zm,mp,cp`, the whole game. |
| `--tools FOLDER` | Where fetched tools are kept. Default: `tools` in the kit. A second run finds them there and downloads nothing. |
| `--skip-bootstrap` | Download nothing. Use the tools that are installed or already in the tools folder. |
| `--result FILE` | Also write the result here. A failed run writes its error here too. |
| `--accept-msvc-license` | You accept [Microsoft's licence for Visual Studio Build Tools](https://go.microsoft.com/fwlink/?LinkId=2179911). When no Visual Studio with the C++ tools and no Windows SDK is installed, Microsoft's compiler libraries and Windows SDK are fetched from Microsoft. Without this option such a PC ends with exit code 20, and the message gives the licence's address. |
| `--msvc-method packages\|installer` | How Microsoft's files are fetched. `packages` (default): into the tools folder, without administrator rights. `installer`: Microsoft's Build Tools installer; Windows asks once for an administrator's consent. |
| `--portable-only` | Fetch the pinned tools and Microsoft's files even when the PC has its own. An installed Visual Studio is left alone; Microsoft's files then need `--accept-msvc-license`. |
| `--allow-unverified` | Accept a tool download whose pin has no SHA-256. Every pin has one today. |
| `--keep-downloads` | Keep the downloaded archives after unpacking. |
| `--ignore-disk-space` | Build even when the free-space estimate says there is too little room. |
| `--no-dlc`, `--jobs N`, `--no-lto`, `--low-memory`, `--redo STEP` | As in `bo2zm_install.py`. |

Running the same command again carries on where the last run stopped: finished build steps and unpacked tools are
kept.

## What it prints

One line for each stage, then the build's own progress, then one result line:

```
>> stage 1/6 game-files: looking for the game, Title Update 18 and the DLC in D:\dumps\Black Ops II
>> stage 2/6 tools: fetching the missing tools into D:\kit\tools
>> stage 3/6 check: checking the tools
>> stage 4/6 disk-space: checking the free disk space
>> stage 5/6 build: building zm, mp, cp for Windows in D:\kit\work
>> stage 6/6 manifest: writing D:\kit\build\recomp.json
>> result: ok D:\kit\build\recomp.json
```

A failed run ends with `>> result: error <code> <name>: <message>`. The game files are checked first, so a wrong
dump fails before anything is downloaded.

## Exit codes

| Code | Name in the result file | Meaning |
|---|---|---|
| 0 | `ok` | The game is built and `recomp.json` is written. |
| 1 | `unexpected-error` | An error the kit did not foresee. The message says what. |
| 2 | `usage` | The command line is wrong, or the work folder's path has spaces. |
| 10 | `game-files-missing` | A game files folder does not exist, or the game was not found in it. |
| 11 | `wrong-game-files` | The game files are not the ones this port is built from: a checksum differs. |
| 12 | `title-update-missing` | Title Update 18 was not found. |
| 20 | `tool-missing` | A tool is missing and was not fetched. The message names each one. Microsoft's files without `--accept-msvc-license` end here. |
| 21 | `tool-download-failed` | A tool could not be downloaded, or its download failed the checksum. |
| 30 | `build-failed` | A build step failed. The message names the step and its log file in `<work>\logs`. |
| 40 | `disk-space` | There is not enough free disk space. |

## The tools it fetches

`source/tools/install/bootstrap_tools.py` holds the list (`PINS`) with each version, address and SHA-256. Each
checksum is the publisher's own value: the digest GitHub lists for a release file, python.org's file list, PyPI's
file metadata.

| Tool | Pinned version | Download | Used for |
|---|---|---|---|
| Git for Windows | 2.56.1.2 (`Git-…-64-bit.tar.bz2`) | 208 MB | bash: every build script is a bash script |
| CMake | 4.4.6 | 55 MB | the C++ builds |
| Ninja | 1.13.2 | 0.3 MB | the C++ builds |
| LLVM | 20.1.8 (`clang+llvm-…-x86_64-pc-windows-msvc.tar.xz`) | 940 MB | clang, lld-link, llvm-rc. Only `bin/` and `lib/clang/` are unpacked. |
| capstone | 5.0.6 (wheel) | 1.3 MB | `tools/codegen_gaps.py`, the Campaign's code generation. Fetched only when `cp` is built. |
| Python | 3.14.11 (embeddable) | 13 MB | Only when no Python 3.11 or later is installed. |

A tool the PC already has in its usual place, in a version the build accepts (CMake 3.25, clang 20), is used as it
is. The build scripts find the fetched tools through `BO2_BASH`, `BO2_CMAKE_DIR`, `BO2_NINJA` and `BO2_LLVM_DIR`,
which `tools/toolchain.sh` already reads; capstone is found through `PYTHONPATH`.

### Microsoft's compiler libraries and the Windows SDK

clang compiles the game against Microsoft's C and C++ headers and links Microsoft's libraries. LLVM ships neither.

1. An installed copy is always used when there is one. It is found the way clang finds it: `vswhere`, the registry,
   the usual folders, and the variables of a Visual Studio command prompt.
2. Without one, and with `--accept-msvc-license`, method `packages` fetches Microsoft's own files into
   `<tools>\msvc`. It reads Microsoft's channel list (`https://aka.ms/vs/17/release/channel`), follows it to the
   package list of Visual Studio 2022, and downloads from Microsoft's servers:
   - the newest toolset's packages `Microsoft.VC.<version>.Tools.HostX64.TargetX64.base`, its English
     `…Tools.HostX64.TargetX64.Res.base`, `…CRT.Headers.base`, `…CRT.x64.Desktop.base`, `…CRT.x64.Store.base` and
     `…CRT.Redist.X64.base` (today `<version>` is `14.44.17.14`; 84 MB together);
   - from the package `Win11SDK_10.0.26100`, nine installer files with the cabinets they name: `Universal CRT
     Headers Libraries and Sources`, `Windows SDK for Windows Store Apps Headers`, `Windows SDK for Windows Store
     Apps Headers OnecoreUap`, `Windows SDK for Windows Store Apps Libs`, `Windows SDK Desktop Headers x86`,
     `Windows SDK Desktop Headers x64`, `Windows SDK Desktop Libs x64`, `Windows SDK OnecoreUap Headers x86` and
     `Windows SDK OnecoreUap Headers x64`.

   Each file is checked against the SHA-256 in Microsoft's package list. The compiler packages are zip files; the
   SDK's installer files are unpacked with `msiexec /a`, which copies files into a folder and installs nothing. No
   administrator rights are needed. ATL and MFC are left out: the build uses neither.
3. Method `installer` downloads `vs_BuildTools.exe`, checks its Microsoft signature, and runs it with `--quiet
   --wait --norestart` for `Microsoft.VisualStudio.Workload.VCTools`,
   `Microsoft.VisualStudio.Component.VC.Tools.x86.x64` and `Microsoft.VisualStudio.Component.Windows11SDK.26100`.
   It installs Visual Studio Build Tools for the whole PC (several gigabytes), and Windows asks once for an
   administrator's consent.

How the build finds them: `app/build_windows.sh` and `campaign/build_windows.sh` only name clang to CMake. Nothing
in them, in `tools/toolchain.sh` or in the CMake presets points at Microsoft's files; clang looks for an installed
copy by itself. For the copy in `<tools>\msvc` the kit sets `INCLUDE` and `LIB`, the variables a Visual Studio
command prompt sets, which clang and lld-link read. The build scripts and compiler flags are unchanged. The copy's
runtime DLLs go on `PATH` during the build, so the kit's own tools start on a PC without the Visual C++
Redistributable.

## Disk and time

These are estimates. No unattended build has been timed.

- Tools, when everything is fetched: about 1.3 GB of downloads and about 5 GB unpacked, plus about 3 GB for
  Microsoft's files with method `packages`. The archives are deleted after unpacking.
- The build: the run asks for about 15 GB in the work folder, plus the size of the chosen modes' game files when the
  game is a disc image or sits on another drive. An extracted game folder on the same drive is hard-linked. The
  output folder needs about 1 GB on the same drive as the work folder, and a copy of the game files on another
  drive. The kit's README asks for about 30 GB for both systems.
- Time: the kit's README gives about half an hour for Zombies alone on a 16-thread PC and more for each extra mode.
  Downloading and unpacking the tools comes on top, once.
- Memory: 16 GB or more. The build picks its number of parallel jobs from the PC's memory.

## The result file: recomp.json

A successful run writes `<out>\recomp.json`, and the same content to `--result`. The format is meant to fit other
recompiled games too: a launcher needs only this file to list, start and back up a game.

```json
{
 "schema_version": 1,
 "status": "ok",
 "game": {"name": "Call of Duty: Black Ops II", "platform": "xbox360", "title_id": "415608C3"},
 "recomp": {"name": "bo2-360-nx", "version": "1.1.0", "commit": "…", "runtime_built": "…"},
 "target": "windows-x86_64",
 "built_at": "2026-12-20T18:00:18Z",
 "install_dir": "windows/bo2zm",
 "modes": [
  {"id": "zm", "name": "Zombies", "program": "windows/bo2zm/bo2zm.exe", "working_dir": "windows/bo2zm",
   "args": ["--fullscreen=true", "--bo2zm_test_mode=zm"]},
  {"id": "mp", "name": "Multiplayer", "program": "windows/bo2zm/bo2zm.exe", "working_dir": "windows/bo2zm",
   "args": ["--fullscreen=true", "--bo2zm_test_mode=mp"]},
  {"id": "cp", "name": "Campaign", "program": "windows/bo2zm/bo2cp.exe", "working_dir": "windows/bo2zm",
   "args": ["--fullscreen=true"]}
 ],
 "default_mode": "zm",
 "dlc": ["…"],
 "saves": {"path": "windows/bo2zm/user",
           "exclude": ["cache", "logs", "0000000000000000/415608C3/00000002", "0000000000000000/415608C3/Headers"]},
 "inputs": {"accepted_sha256": {"disc/default_mp.xex": "…", "disc/default.xex": "…",
                                "title-update-18/default_mp.xexp": "…",
                                "decrypted/default_mp.image.bin": "…", "decrypted/default.image.bin": "…"}},
 "process": {"relaunches": true, "note": "…", "programs": ["windows/bo2zm/bo2cp.exe", "windows/bo2zm/bo2zm.exe"]},
 "requirements": {"gpu": "Vulkan 1.3", "runtime": "Microsoft Visual C++ Redistributable (x64)"}
}
```

| Field | Meaning |
|---|---|
| `schema_version` | 1. A change that breaks readers raises it. |
| `status` | `ok` here. A failed run's `--result` file has `error`, with `exit_code`, `error` (the name from the table above), `stage` and `message`. |
| `game` | The original game: its name, its platform and the platform's title id. |
| `recomp` | The port that was built: its name and version, and the commit and build time of the kit's prebuilt runtime package. |
| `target` | The system the programs run on. |
| `install_dir` | The folder that holds the whole game. Moving it keeps the game working. |
| `modes` | One entry for each built mode. `program`, `working_dir` and every other path in the file are relative to the folder of `recomp.json`, with forward slashes. `args` are the arguments for full-screen play with a controller. |
| `default_mode` | The mode to start when the player picked none. |
| `dlc` | The DLC packs that were installed. |
| `saves.path` | The folder with the player's saves and settings. `saves.exclude` lists what inside it the build or the game can make again (the DLC, caches, logs). |
| `inputs.accepted_sha256` | The checksums of the only game files this port is built from. A launcher can check a dump against the first three before it starts a build. |
| `process` | `relaunches` is true: choosing another mode in the game's menus ends the process and starts the game again as a new one, with the same command line. `programs` are the programs to watch: the game is running while any of them runs. |
| `requirements` | What the PC needs to play. |

Notes on the arguments:

- The game accepts every setting of its toml file as `--name=value`. Give each option once: when one is repeated the
  game drops every option.
- `--bo2zm_test_mode=zm|mp` starts that mode for this run and leaves the player's saved choice alone. The source
  calls it a test helper. `bo2zm_boot_zombies` is a legacy setting that only seeds the saved choice on the first
  start, so the manifest does not use it.
- Without `--user_data_root` the game keeps its saves in `user` beside the program, because the build creates that
  folder.

## The Visual C++ runtime

Investigated, and left as it is.

- Where the linkage is set: nowhere. `app/CMakeLists.txt`, `campaign/CMakeLists.txt`, `sdk/CMakeLists.txt` and
  `sdk/cmake/*.cmake` never set `CMAKE_MSVC_RUNTIME_LIBRARY` or `MSVC_RUNTIME_LIBRARY`, and the build scripts pass no
  such option. With `cmake_minimum_required(VERSION 3.25)` CMake's default applies: the DLL runtime
  (`MultiThreadedDLL` for the `RelWithDebInfo` build). In the kit's bundled third-party sources only
  `sdk/thirdparty/vulkan-loader/CMakeLists.txt` (line 40) picks the static runtime, for itself.
- The game is four modules that share one runtime: `bo2zm.exe` or `bo2cp.exe`, `rexruntimerd.dll`,
  `TracyClientrd.dll` and `rexgpu-xenosrd.dll`. They need `vcruntime140.dll`, `vcruntime140_1.dll` and
  `msvcp140.dll`, which the Visual C++ Redistributable installs.
- A static runtime would touch: one line before `project()` in `app/CMakeLists.txt` and `campaign/CMakeLists.txt`
  (`set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")`), or
  `-DCMAKE_MSVC_RUNTIME_LIBRARY=MultiThreaded` in both `build_windows.sh` files. Each of the four modules would then
  carry its own copy of the runtime with its own heap, which is unsafe for C++ objects that cross between them. A
  safe static build also needs the three DLLs built as static libraries (`sdk/src/graphics/CMakeLists.txt` already
  has a `STATIC` branch for `rexgpu-xenos`), which is a change to the SDK's build.
- App-local DLLs would touch only the layout step: `step_layout_windows` in `tools/install/bo2zm_install.py` would
  copy the DLLs of `VC\Redist\MSVC\<version>\x64\Microsoft.VC143.CRT` beside the programs.
  `bootstrap_tools.find_msvc()` already returns that folder as `redist`, for an installed copy and for the fetched
  one. No build flag changes. Microsoft's licence terms for redistributing those DLLs apply.
- The kit's own tools in `runtime/host` (`xexdump.exe`, `rexglue.exe`, `rexruntime.dll`, the shader tools) are
  prebuilt with the DLL runtime. Only a new runtime package (`tools/build_host.sh`, `make_runtime.py`) changes
  that. The unattended run puts the fetched runtime DLLs on `PATH` for them.

## What remains manual

- Dumping the game. The kit needs the player's own Xbox 360 copy and Title Update 18.
- Accepting Microsoft's licence: the launcher passes `--accept-msvc-license` after the player agreed.
- One administrator consent, only with `--msvc-method installer`.
- The Visual C++ Redistributable on a PC that has none, to start the finished game (see above).
- Making a kit from this branch: `make_kit.py` still needs a runtime package and an exported source tree with the
  SDK's third-party sources. `--windows-only` makes a kit without the Switch driver.

## For maintainers

- A new tool version: change `version`, `url` and `sha256` in `PINS` together, and take the checksum from the
  publisher. The Python pin is also in `Unattended build.cmd`.
- Microsoft's files follow the live channel of Visual Studio 2022, so the toolset version moves with Microsoft's
  updates. `MSVC_MANIFEST_URL` in `bootstrap_tools.py` pins one package list instead.
- `WORK_BYTES`, `OUT_BYTES` (`unattended_build.py`), `MICROSOFT_BYTES` and each pin's `unpacked_mb`
  (`bootstrap_tools.py`) are estimates to replace with measured values.
