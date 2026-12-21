"""Fetches portable copies of the tools the Windows build needs into one folder, and finds Microsoft's libraries.

The unattended build (unattended_build.py) uses this module so a PC with none of the tools installed can still build
the game. It can also be run by hand:

  python bootstrap_tools.py --tools <folder> [--only git,cmake,ninja,llvm,capstone,python] [--portable-only]
                            [--no-download] [--allow-unverified] [--keep-downloads] [--list]
                            [--accept-msvc-license] [--msvc-method packages|installer]

What it fetches (the PINS table below has the exact versions, addresses and checksums):

  git        Git for Windows, for its bash: every build script is a bash script
  cmake      Kitware CMake
  ninja      Ninja
  llvm       LLVM's clang, lld-link and llvm-rc
  capstone   the Python package tools/codegen_gaps.py imports (the Campaign's code generation)
  python     Python's embeddable package, only when the Python that runs this is older than 3.11

Each tool goes to <tools>/<name>-<version>. A tool this PC already has in its usual place, in a version the build
accepts, is used as it is and nothing is downloaded for it (--portable-only turns that off). A download is checked
against its pinned SHA-256 before it is unpacked; a pin without a checksum is refused unless --allow-unverified is
given. Archives are unpacked with Python's own zipfile and tarfile.

The build scripts find the tools through the BO2_* variables of tools/toolchain.sh; environment() returns them for
what bootstrap() found.

Microsoft's compiler libraries and the Windows SDK are a separate step, at the end of this file: clang needs their
headers and import libraries, and they have their own licence. detect_microsoft() finds an installed copy, which is
always preferred. acquire_microsoft() fetches them when none is installed and the player accepted Microsoft's licence
(--accept-msvc-license): Microsoft's own packages into <tools>/msvc without administrator rights, or, with
--msvc-method installer, Microsoft's Build Tools installer.

This file runs on Python 3.6 and later, so it can fetch a newer Python for the build.
"""
import argparse
import glob
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile

NAME = "bo2-360-nx"
USER_AGENT = NAME + "-bootstrap"

# The versions the build accepts from a tool that is already installed.
PYTHON_MIN = (3, 11)
CMAKE_MIN = (3, 25)   # cmake_minimum_required of app/, campaign/ and sdk/
LLVM_MIN = (20,)      # docs/building.md: "LLVM / clang 20 or later"

# The pinned downloads. sha256 is the publisher's own value: the "digest" GitHub lists for a release file, the file
# list of python.org, PyPI's file metadata. A pin whose sha256 is None is refused unless --allow-unverified is given:
#
#   MAINTAINER: when you change a version, take the new sha256 from the publisher and never from the download itself.
#
# probe is a file that shows the tool is unpacked. strip is the number of leading folders of the archive to drop.
# keep, when given, limits what is unpacked to the paths that start with one of its entries. download_mb and
# unpacked_mb are rounded sizes for the free-space check, measured on the first unattended build (2026-12-20).
PINS = {
    "python": {
        "version": "3.14.11",
        "url": "https://www.python.org/ftp/python/3.14.11/python-3.14.11-embed-amd64.zip",
        "sha256": "52b9775fe08eb7344068fb2ea161482cd78fdccbbe921603271cd60aaaec5964",
        "archive": "zip", "strip": 0, "probe": "python.exe", "download_mb": 13, "unpacked_mb": 30,
    },
    # The complete Git for Windows tree as a tar archive. The same release also has PortableGit, a self-extracting
    # 7z program; the tar archive holds the same files and unpacks with Python alone.
    "git": {
        "version": "2.56.1.2",
        "url": "https://github.com/git-for-windows/git/releases/download/v2.56.1.windows.2/"
               "Git-2.56.1.2-64-bit.tar.bz2",
        "sha256": "72af905d9b890c0d3f9d5107dad790cc9a6218d9fd66514556cb790e5ea91875",
        "archive": "tar", "strip": 0, "probe": "bin/bash.exe", "download_mb": 208, "unpacked_mb": 700,
    },
    "cmake": {
        "version": "4.4.6",
        "url": "https://github.com/Kitware/CMake/releases/download/v4.4.6/cmake-4.4.6-windows-x86_64.zip",
        "sha256": "fb1f767933b9a3c4676599457844abbd8e02c2ad5d363adb60883257836d9938",
        "archive": "zip", "strip": 1, "probe": "bin/cmake.exe", "download_mb": 55, "unpacked_mb": 160,
    },
    "ninja": {
        "version": "1.13.2",
        "url": "https://github.com/ninja-build/ninja/releases/download/v1.13.2/ninja-win.zip",
        "sha256": "07fc8261b42b20e71d1720b39068c2e14ffcee6396b76fb7a795fb460b78dc65",
        "archive": "zip", "strip": 0, "probe": "ninja.exe", "download_mb": 1, "unpacked_mb": 1,
    },
    # Only the programs (bin/) and clang's own headers and runtime libraries (lib/clang/) are unpacked: the build
    # links none of LLVM's static libraries.
    "llvm": {
        "version": "20.1.8",
        "url": "https://github.com/llvm/llvm-project/releases/download/llvmorg-20.1.8/"
               "clang%2Bllvm-20.1.8-x86_64-pc-windows-msvc.tar.xz",
        "sha256": "f229769f11d6a6edc8ada599c0cda964b7dee6ab1a08c6cf9dd7f513e85b107f",
        "archive": "tar", "strip": 1, "keep": ("bin/", "lib/clang/"), "probe": "bin/clang++.exe",
        "download_mb": 940, "unpacked_mb": 3400,
    },
    "capstone": {
        "version": "5.0.6",
        "url": "https://files.pythonhosted.org/packages/da/72/"
               "ff7894c2fb5716d9a3ce9c27ba34b29d991a11d8442d2ef0fcdc5564ba7e/capstone-5.0.6-py3-none-win_amd64.whl",
        "sha256": "761c3deae00b22ac697081cdae1383bb90659dd0d79387a09cf5bdbb22b17064",
        "archive": "zip", "strip": 0, "probe": "capstone/__init__.py", "download_mb": 2, "unpacked_mb": 10,
    },
}
BUILD_TOOLS = ("git", "cmake", "ninja", "llvm")
MARKER = ".bo2-tool.json"


def say(text=""):
    print(text, flush=True)


class BootstrapError(Exception):
    """kind: "download" (fetching or checking a download failed), "unpack" (a checked download could not be
    unpacked) or "missing" (a tool is not there and was not fetched)."""

    def __init__(self, text, kind="download"):
        super().__init__(text)
        self.kind = kind


# --- Small helpers ---------------------------------------------------------------------------------------------------

def version_tuple(text):
    """The first dotted number in text as a tuple of ints: "cmake version 4.4.6" gives (4, 4, 6). () when none."""
    m = re.search(r"(\d+(?:\.\d+)+|\d+)", text or "")
    return tuple(int(p) for p in m.group(1).split(".")) if m else ()


def at_least(version, minimum):
    return bool(version) and tuple(version[:len(minimum)]) >= tuple(minimum)


def quiet_flags():
    """Keeps a console program from opening a window of its own when this process has none."""
    return getattr(subprocess, "CREATE_NO_WINDOW", 0)


def first_line(command):
    """The first line a program prints (its version), or "" when it cannot run."""
    try:
        r = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                           timeout=60, creationflags=quiet_flags())
    except (OSError, subprocess.SubprocessError):
        return ""
    lines = r.stdout.decode("utf-8", "replace").strip().splitlines()
    return lines[0].strip() if lines else ""


def long_path(path):
    """path in the form Windows accepts beyond 260 characters."""
    path = os.path.abspath(path)
    if os.name == "nt" and not path.startswith("\\\\"):
        return "\\\\?\\" + path
    return path


def real_path(path):
    """The absolute path with every junction, symbolic link and short name on the way replaced by the folder it
    leads to. "msiexec /a" ends with code 1620 when the installer file is reached through a junction and with code
    1603 when the target folder is. A folder on a mapped network drive keeps its drive letter: the build tools need
    one."""
    path = os.path.abspath(path)
    real = os.path.realpath(path)
    return path if real.startswith("\\\\") and not path.startswith("\\\\") else real


def tool_folder(tools, name):
    return os.path.join(tools, "{}-{}".format(name, PINS[name]["version"]))


def unpacked(tools, name):
    """The folder of the pinned copy of a tool when it is completely unpacked, else None."""
    folder = tool_folder(tools, name)
    if os.path.isfile(os.path.join(folder, MARKER)) and os.path.isfile(os.path.join(folder, PINS[name]["probe"])):
        return folder
    return None


# --- Downloading -----------------------------------------------------------------------------------------------------

def file_sha256(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 22), b""):
            h.update(chunk)
    return h.hexdigest()


def download(name, folder, allow_unverified=False, attempts=3):
    """Fetches the pinned archive of a tool into folder and checks it. Returns the file."""
    pin = PINS[name]
    if not pin["sha256"] and not allow_unverified:
        raise BootstrapError("{} {} has no pinned SHA-256, so its download cannot be checked. A maintainer fills it "
                             "in in tools/install/bootstrap_tools.py; --allow-unverified downloads it unchecked."
                             .format(name, pin["version"]))
    os.makedirs(folder, exist_ok=True)
    target = os.path.join(folder, pin["url"].rsplit("/", 1)[1].replace("%2B", "+"))
    if os.path.isfile(target) and pin["sha256"] and file_sha256(target) == pin["sha256"]:
        return target
    part = target + ".part"
    error = None
    for attempt in range(1, attempts + 1):
        try:
            digest = fetch(pin["url"], part, name)
        except (urllib.error.URLError, OSError, ValueError) as e:
            error = e
            say("    attempt {} of {} failed: {}".format(attempt, attempts, e))
            time.sleep(5 * attempt)
            continue
        if pin["sha256"] and digest != pin["sha256"]:
            os.remove(part)
            raise BootstrapError("the download of {} {} does not match its pinned SHA-256 (got {}, expected {}): "
                                 "nothing was unpacked".format(name, pin["version"], digest, pin["sha256"]))
        if not pin["sha256"]:
            say("    {}: NOT CHECKED (no pinned SHA-256); the file's SHA-256 is {}".format(name, digest))
        os.replace(part, target)
        return target
    raise BootstrapError("{} {} could not be downloaded from {}: {}".format(name, pin["version"], pin["url"], error))


def fetch(url, path, label, hosts=None):
    """url into path. Returns the SHA-256 of what was written. hosts: when given, the address the download ends at
    (after redirects) must be on one of these hosts or a subdomain of one."""
    if not url.startswith("https://"):
        raise ValueError("only https downloads are accepted: " + url)
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    h = hashlib.sha256()
    with urllib.request.urlopen(request, timeout=60) as response, open(path, "wb") as f:
        if hosts and not on_hosts(response.geturl(), hosts):
            raise ValueError("the download of {} ended at {}, which is not one of {}"
                             .format(url, response.geturl(), ", ".join(hosts)))
        total = int(response.headers.get("Content-Length") or 0)
        done, shown = 0, 0
        while True:
            chunk = response.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
            h.update(chunk)
            done += len(chunk)
            if total and done * 10 // total > shown:
                shown = done * 10 // total
                if total > 50 << 20:
                    say("    {}: {} % of {:.0f} MB".format(label, shown * 10, total / 1e6))
        if total and done != total:
            raise ValueError("the download ended after {} of {} bytes".format(done, total))
    return h.hexdigest()


def on_hosts(url, hosts):
    parts = urllib.parse.urlsplit(url)
    host = (parts.hostname or "").lower()
    return parts.scheme == "https" and any(host == h or host.endswith("." + h) for h in hosts)


def fetch_checked(url, target, sha256, label, hosts=None, attempts=3):
    """url into target, checked against sha256 (hexadecimal, any case). A file already there with that checksum is
    kept."""
    sha256 = sha256.lower()
    if os.path.isfile(target) and file_sha256(target) == sha256:
        return target
    os.makedirs(os.path.dirname(target), exist_ok=True)
    error = None
    for attempt in range(1, attempts + 1):
        try:
            digest = fetch(url, target + ".part", label, hosts)
        except (urllib.error.URLError, OSError, ValueError) as e:
            error = e
            say("    attempt {} of {} failed: {}".format(attempt, attempts, e))
            time.sleep(5 * attempt)
            continue
        if digest != sha256:
            os.remove(target + ".part")
            raise BootstrapError("the download of {} does not match its SHA-256 (got {}, expected {}): nothing was "
                                 "unpacked".format(label, digest, sha256))
        os.replace(target + ".part", target)
        return target
    raise BootstrapError("{} could not be downloaded from {}: {}".format(label, url, error))


# --- Unpacking -------------------------------------------------------------------------------------------------------

def member_path(name, strip, keep):
    """Where an archive member goes, relative to the tool's folder; None for a member that is left out. A name that
    would leave the folder is refused."""
    parts = [p for p in name.replace("\\", "/").split("/") if p not in ("", ".")]
    if ".." in parts or (parts and ":" in parts[0]) or name.startswith(("/", "\\")):
        raise BootstrapError("the archive holds an unsafe path: " + name)
    parts = parts[strip:]
    if not parts:
        return None
    rel = "/".join(parts)
    if keep and not any(rel.startswith(k) or k.startswith(rel + "/") for k in keep):
        return None
    return rel


def unpack_zip(archive, dest, strip, keep, unquote=False):
    """unquote: the names are percent-encoded, as in a Visual Studio package (.vsix)."""
    count = 0
    with zipfile.ZipFile(archive) as z:
        for info in z.infolist():
            rel = member_path(urllib.parse.unquote(info.filename) if unquote else info.filename, strip, keep)
            if rel is None:
                continue
            target = long_path(os.path.join(dest, *rel.split("/")))
            if info.is_dir():
                os.makedirs(target, exist_ok=True)
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with z.open(info) as src, open(target, "wb") as dst:
                shutil.copyfileobj(src, dst, 1 << 20)
            count += 1
    return count


def unpack_tar(archive, dest, strip, keep):
    """Files and folders are written as they come. Links (Git for Windows' archive has hard links between its
    programs) become copies once every file is there, so nothing needs the right to make links."""
    count, links = 0, []
    with tarfile.open(archive, "r:*") as t:
        for member in t:
            rel = member_path(member.name, strip, keep)
            if rel is None:
                continue
            target = long_path(os.path.join(dest, *rel.split("/")))
            if member.isdir():
                os.makedirs(target, exist_ok=True)
            elif member.isfile():
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with t.extractfile(member) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
                count += 1
            elif member.issym() or member.islnk():
                if member.issym():
                    base = member.name.replace("\\", "/").rsplit("/", 1)[0] if "/" in member.name else ""
                    source = os.path.normpath(os.path.join(base, member.linkname)).replace("\\", "/")
                else:
                    source = member.linkname
                if source.startswith(("..", "/")):
                    continue  # a link out of the archive: left out
                source_rel = member_path(source, strip, None)
                if source_rel:
                    links.append((target, long_path(os.path.join(dest, *source_rel.split("/")))))
    # A link's source may be a link too: copy what can be copied until nothing changes.
    while links:
        left = []
        for target, source in links:
            if os.path.isfile(source):
                os.makedirs(os.path.dirname(target), exist_ok=True)
                shutil.copyfile(source, target)
                count += 1
            elif os.path.isdir(source):
                if not os.path.isdir(target):
                    shutil.copytree(source, target)
            else:
                left.append((target, source))
        if len(left) == len(links):
            break  # links to files that were left out
        links = left
    return count


def unpack(name, archive, tools):
    """The archive into <tools>/<name>-<version>, complete or not at all: it is unpacked beside the folder and moved
    into place, and the marker file is written last."""
    pin = PINS[name]
    dest = tool_folder(tools, name)
    partial = dest + ".partial"
    for stale in (partial, dest):
        if os.path.isdir(stale):
            shutil.rmtree(long_path(stale))
    os.makedirs(partial)
    count = (unpack_zip if pin["archive"] == "zip" else unpack_tar)(archive, partial, pin["strip"], pin.get("keep"))
    if not os.path.isfile(os.path.join(partial, pin["probe"])):
        raise BootstrapError("the archive of {} {} has no {}: it is not the expected file"
                             .format(name, pin["version"], pin["probe"]))
    os.replace(partial, dest)
    with open(os.path.join(dest, MARKER), "w", encoding="utf-8") as f:
        json.dump({"name": name, "version": pin["version"], "url": pin["url"], "sha256": pin["sha256"],
                   "files": count}, f, indent=1)
    return dest


def ensure(name, tools, download_allowed=True, allow_unverified=False, keep_downloads=False):
    """The folder of the pinned copy of a tool, fetched and unpacked when it is not there yet. None when it is not
    there and downloading is off."""
    folder = unpacked(tools, name)
    if folder:
        return folder
    if not download_allowed:
        return None
    pin = PINS[name]
    say("  {} {}: downloading ({} MB)".format(name, pin["version"], pin["download_mb"]))
    archive = download(name, os.path.join(tools, "downloads"), allow_unverified)
    say("  {} {}: unpacking".format(name, pin["version"]))
    try:
        folder = unpack(name, archive, tools)
    except (OSError, tarfile.TarError, zipfile.BadZipFile, EOFError) as e:
        raise BootstrapError("{} {} could not be unpacked: {}".format(name, pin["version"], e))
    if not keep_downloads:
        os.remove(archive)
    return folder


# --- Tools already on this PC ----------------------------------------------------------------------------------------

def system_bash():
    for candidate in (os.environ.get("BO2_BASH", ""),
                      os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "Git", "bin", "bash.exe")):
        if candidate and os.path.isfile(candidate):
            return candidate
    return None


def system_cmake_dir():
    for folder in (os.environ.get("BO2_CMAKE_DIR", ""),
                   os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "CMake", "bin")):
        exe = os.path.join(folder, "cmake.exe") if folder else ""
        if exe and os.path.isfile(exe) and at_least(version_tuple(first_line([exe, "--version"])), CMAKE_MIN):
            return folder
    return None


def system_ninja():
    candidates = [os.environ.get("BO2_NINJA", "")]
    candidates += sorted(glob.glob(os.path.join(os.environ.get("LOCALAPPDATA", ""), "Microsoft", "WinGet", "Packages",
                                                "Ninja-build.Ninja_*", "ninja.exe")))
    candidates.append(shutil.which("ninja") or "")
    for exe in candidates:
        if exe and os.path.isfile(exe) and version_tuple(first_line([exe, "--version"])):
            return exe
    return None


def system_llvm_dir():
    for folder in (os.environ.get("BO2_LLVM_DIR", ""),
                   os.path.join(os.environ.get("ProgramFiles", r"C:\Program Files"), "LLVM", "bin")):
        exe = os.path.join(folder, "clang++.exe") if folder else ""
        if exe and os.path.isfile(exe) and at_least(version_tuple(first_line([exe, "--version"])), LLVM_MIN) \
                and os.path.isfile(os.path.join(folder, "lld-link.exe")):
            return folder
    return None


def capstone_importable(python=None, extra_path=None):
    """Whether "import capstone" works in a script the build starts with this Python."""
    env = dict(os.environ)
    if extra_path:
        env["PYTHONPATH"] = extra_path + (os.pathsep + env["PYTHONPATH"] if env.get("PYTHONPATH") else "")
    try:
        r = subprocess.run([python or sys.executable, "-c", "import capstone"], env=env, stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=120,
                           creationflags=quiet_flags())
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def add_to_embedded_python(folder, python=None):
    """Python's embeddable package reads its module folders from python<version>._pth beside python.exe and ignores
    PYTHONPATH, so the folder is added to that file. A normal Python has no such file and nothing happens."""
    for pth in glob.glob(os.path.join(os.path.dirname(python or sys.executable), "python*._pth")):
        with open(pth, encoding="utf-8") as f:
            lines = f.read().splitlines()
        if folder not in lines:
            with open(pth, "w", encoding="utf-8") as f:
                f.write("\n".join(lines + [folder]) + "\n")


# --- The whole set ---------------------------------------------------------------------------------------------------

def bootstrap(tools, need=BUILD_TOOLS + ("capstone",), download_allowed=True, allow_unverified=False,
              portable_only=False, keep_downloads=False, python=None):
    """Finds or fetches each tool in need. Returns {"bash", "cmake_dir", "ninja", "llvm_dir", "pydeps", "sources"}:
    a path for each tool that is there, None for one that is missing; pydeps is the folder with capstone when the
    pinned copy is used, and sources says where each tool came from ("portable", "system" or "missing")."""
    tools = os.path.abspath(tools)
    found = {"bash": None, "cmake_dir": None, "ninja": None, "llvm_dir": None, "pydeps": None, "sources": {}}
    options = dict(download_allowed=download_allowed, allow_unverified=allow_unverified,
                   keep_downloads=keep_downloads)

    def resolve(name, key, system, inside):
        if name not in need:
            return
        folder = unpacked(tools, name)
        if not folder and not portable_only:
            path = system()
            if path:
                found[key], found["sources"][name] = path, "system"
                say("  {}: using {}".format(name, path))
                return
        folder = folder or ensure(name, tools, **options)
        if folder:
            found[key], found["sources"][name] = os.path.join(folder, *inside), "portable"
            say("  {} {}: {}".format(name, PINS[name]["version"], folder))
        else:
            found["sources"][name] = "missing"
            say("  {}: not found".format(name))

    resolve("git", "bash", system_bash, ("bin", "bash.exe"))
    resolve("cmake", "cmake_dir", system_cmake_dir, ("bin",))
    resolve("ninja", "ninja", system_ninja, ("ninja.exe",))
    resolve("llvm", "llvm_dir", system_llvm_dir, ("bin",))
    if "capstone" in need:
        folder = unpacked(tools, "capstone")
        if not folder and not portable_only and capstone_importable(python):
            found["sources"]["capstone"] = "system"
            say("  capstone: this Python has it")
        else:
            folder = folder or ensure("capstone", tools, **options)
            if folder:
                found["pydeps"], found["sources"]["capstone"] = folder, "portable"
                add_to_embedded_python(folder, python)
                say("  capstone {}: {}".format(PINS["capstone"]["version"], folder))
            else:
                found["sources"]["capstone"] = "missing"
                say("  capstone: not found")
    return found


def environment(found, base=None):
    """The variables that point the build scripts (tools/toolchain.sh, bo2zm_install.py) at what bootstrap() found."""
    base = os.environ if base is None else base
    env = {}
    if found.get("bash"):
        env["BO2_BASH"] = found["bash"]
    if found.get("cmake_dir"):
        env["BO2_CMAKE_DIR"] = found["cmake_dir"]
    if found.get("ninja"):
        env["BO2_NINJA"] = found["ninja"]
    if found.get("llvm_dir"):
        env["BO2_LLVM_DIR"] = found["llvm_dir"]
    if found.get("pydeps"):
        env["PYTHONPATH"] = found["pydeps"] + (os.pathsep + base["PYTHONPATH"] if base.get("PYTHONPATH") else "")
    return env


def download_bytes(tools, need, portable_only=False):
    """About how many bytes fetching the missing tools of need takes in the tools folder (archive plus unpacked)."""
    total = 0
    probes = {"git": system_bash, "cmake": system_cmake_dir, "ninja": system_ninja, "llvm": system_llvm_dir,
              "capstone": capstone_importable}
    for name in need:
        if unpacked(tools, name) or (not portable_only and name in probes and probes[name]()):
            continue
        total += (PINS[name]["download_mb"] + PINS[name]["unpacked_mb"]) * 1000000
    return total


# --- Microsoft's compiler libraries and the Windows SDK --------------------------------------------------------------
#
# clang compiles the game against Microsoft's C and C++ headers and links Microsoft's import libraries, so the build
# needs two more pieces that LLVM does not ship:
#
#   the MSVC x64 tools   VC\Tools\MSVC\<version>\include and \lib\x64 of Visual Studio or its Build Tools
#   the Windows SDK      Windows Kits\10\Include\<version> and \Lib\<version>
#
# An installed copy is found through vswhere, the registry and the usual folders, and is always the one used.
# Without one, acquire_microsoft() makes a portable copy in <tools>/msvc, in the layout an installed copy has
# (<tools>/msvc/VC/Tools/MSVC/<version>/..., <tools>/msvc/Windows Kits/10/...).
#
# How the build finds them. app/build_windows.sh and campaign/build_windows.sh only name clang to CMake; nothing in
# them, in tools/toolchain.sh or in the CMake presets points at Microsoft's files. clang looks for an installed
# Visual Studio and Windows SDK by itself. For a portable copy the same thing a Visual Studio command prompt does
# works: the INCLUDE and LIB variables, which clang and lld-link read (microsoft_environment() returns them, and
# bo2zm_install.py adds them to the environment of every build step). No build flag changes.

MSVC_FILES = ("include/vcruntime.h", "include/vector", "lib/x64/msvcrt.lib", "lib/x64/msvcprt.lib",
              "lib/x64/vcruntime.lib")
SDK_INCLUDES = ("ucrt/stdio.h", "um/windows.h", "shared/winapifamily.h")
SDK_LIBS = ("ucrt/x64/ucrt.lib", "um/x64/kernel32.lib")
# Set to 1 by --portable-only: Microsoft's files come from the tools folder even when Visual Studio is installed.
PORTABLE_ONLY_VARIABLE = "BO2_MSVC_PORTABLE_ONLY"


def program_files():
    return [p for p in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles")) if p]


def registry_values(key):
    """{name: value} of a key of HKEY_LOCAL_MACHINE, from both registry views; empty when it is not there."""
    try:
        import winreg
    except ImportError:
        return {}
    values = {}
    for view in (winreg.KEY_WOW64_32KEY, winreg.KEY_WOW64_64KEY):
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key, 0, winreg.KEY_READ | view) as k:
                for i in range(winreg.QueryInfoKey(k)[1]):
                    name, value, _ = winreg.EnumValue(k, i)
                    if isinstance(value, str):
                        values.setdefault(name, value)
        except OSError:
            pass
    return values


def visual_studio_folders():
    """Every Visual Studio or Build Tools folder on this PC, as (folder, how it was found)."""
    found = []
    for pf in program_files():
        vswhere = os.path.join(pf, "Microsoft Visual Studio", "Installer", "vswhere.exe")
        if os.path.isfile(vswhere):
            try:
                r = subprocess.run([vswhere, "-all", "-products", "*", "-prerelease", "-format", "json", "-utf8",
                                    "-nologo"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                   stderr=subprocess.DEVNULL, timeout=60, creationflags=quiet_flags())
                for entry in json.loads(r.stdout.decode("utf-8", "replace") or "[]"):
                    if entry.get("installationPath"):
                        found.append((entry["installationPath"], "vswhere"))
            except (OSError, ValueError, subprocess.SubprocessError):
                pass
            break
    for folder in registry_values(r"SOFTWARE\Microsoft\VisualStudio\SxS\VS7").values():
        found.append((folder, "the registry"))
    for pf in program_files():
        for folder in glob.glob(os.path.join(pf, "Microsoft Visual Studio", "*", "*")):
            found.append((folder, "its usual folder"))
    seen, unique = set(), []
    for folder, how in found:
        key = os.path.normcase(os.path.normpath(folder))
        if key not in seen and os.path.isdir(folder):
            seen.add(key)
            unique.append((os.path.normpath(folder), how))
    return unique


def lacking(folder, files):
    return [f for f in files if not os.path.isfile(os.path.join(folder, *f.split("/")))]


def newest(folders):
    return sorted(folders, key=lambda f: version_tuple(os.path.basename(f)))[-1] if folders else None


def portable_microsoft_only(environ=None):
    """Whether only the copy in the tools folder counts (--portable-only sets BO2_MSVC_PORTABLE_ONLY=1): an installed
    Visual Studio and Windows SDK are then left alone."""
    environ = os.environ if environ is None else environ
    return environ.get(PORTABLE_ONLY_VARIABLE) == "1"


def find_msvc(tools=None, environ=None):
    """The MSVC x64 tools: ({"folder", "version", "source", "portable", "redist"}, "") or (None, why not)."""
    environ = os.environ if environ is None else environ
    installed = not portable_microsoft_only(environ)
    # (folder with VC\Tools\MSVC, how it was found, portable): an installed copy comes first
    roots = [(folder, how, False) for folder, how in visual_studio_folders()] if installed else []
    if tools:
        roots.append((os.path.join(tools, "msvc"), "the tools folder", True))
    candidates = []
    if installed and environ.get("VCToolsInstallDir"):
        candidates.append((environ["VCToolsInstallDir"].rstrip("\\/"), "VCToolsInstallDir", False, None))
    for root, how, portable in roots:
        versions = [v for v in glob.glob(os.path.join(root, "VC", "Tools", "MSVC", "*")) if os.path.isdir(v)]
        for folder in sorted(versions, key=lambda f: version_tuple(os.path.basename(f)), reverse=True):
            candidates.append((folder, how, portable, root))
    incomplete = ""
    for folder, how, portable, root in candidates:
        missing = lacking(folder, MSVC_FILES)
        if missing:
            incomplete = incomplete or "{} lacks {}".format(folder, ", ".join(missing))
            continue
        redist = None
        if root:
            redist = newest([d for d in glob.glob(os.path.join(root, "VC", "Redist", "MSVC", "*", "x64",
                                                               "Microsoft.VC*.CRT")) if os.path.isdir(d)])
        return {"folder": folder, "version": os.path.basename(folder), "source": how, "portable": portable,
                "redist": redist}, ""
    return None, incomplete or "no Visual Studio or Build Tools with the C++ tools was found"


def find_windows_sdk(tools=None, environ=None):
    """The Windows SDK: ({"folder", "version", "source", "portable"}, "") or (None, why not)."""
    environ = os.environ if environ is None else environ
    roots = []
    if not portable_microsoft_only(environ):
        if environ.get("WindowsSdkDir"):
            roots.append((environ["WindowsSdkDir"].rstrip("\\/"), "WindowsSdkDir", False))
        kits = registry_values(r"SOFTWARE\Microsoft\Windows Kits\Installed Roots").get("KitsRoot10")
        if kits:
            roots.append((kits.rstrip("\\/"), "the registry", False))
        for pf in program_files():
            roots.append((os.path.join(pf, "Windows Kits", "10"), "its usual folder", False))
    if tools:
        roots.append((os.path.join(tools, "msvc", "Windows Kits", "10"), "the tools folder", True))
    incomplete = ""
    for root, how, portable in roots:
        versions = [os.path.basename(v) for v in glob.glob(os.path.join(root, "Include", "10.*")) if os.path.isdir(v)]
        for version in sorted(versions, key=version_tuple, reverse=True):
            missing = ["Include/{}/{}".format(version, f)
                       for f in lacking(os.path.join(root, "Include", version), SDK_INCLUDES)]
            missing += ["Lib/{}/{}".format(version, f)
                        for f in lacking(os.path.join(root, "Lib", version), SDK_LIBS)]
            if missing:
                incomplete = incomplete or "{} lacks {}".format(root, ", ".join(missing))
                continue
            return {"folder": root, "version": version, "source": how, "portable": portable}, ""
    return None, incomplete or "no Windows 10 or 11 SDK was found"


def detect_microsoft(tools=None, environ=None):
    """{"msvc", "sdk", "missing"}: what was found, and one sentence for each piece that is missing."""
    msvc, why_msvc = find_msvc(tools, environ)
    sdk, why_sdk = find_windows_sdk(tools, environ)
    missing = []
    if not msvc:
        missing.append("the Microsoft C++ compiler libraries (MSVC x64 tools: the headers, msvcrt.lib, msvcprt.lib "
                       "and vcruntime.lib) were not found ({}): install Visual Studio Build Tools with \"Desktop "
                       "development with C++\"".format(why_msvc))
    if not sdk:
        missing.append("the Windows SDK (windows.h, the universal C runtime headers, kernel32.lib and ucrt.lib for "
                       "x64) was not found ({}): it is part of the same \"Desktop development with C++\" workload"
                       .format(why_sdk))
    return {"msvc": msvc, "sdk": sdk, "missing": missing}


def microsoft_environment(status, base=None):
    """The variables clang and lld-link need for a portable copy (<tools>/msvc): the INCLUDE and LIB lists a Visual
    Studio command prompt sets. An installed copy needs none: clang finds it by itself, the same way this file does.
    Nothing is returned when INCLUDE and LIB are already set (a Visual Studio command prompt); with --portable-only
    the portable copy's lists replace them."""
    base = os.environ if base is None else base
    msvc, sdk = status.get("msvc"), status.get("sdk")
    if not msvc or not sdk or not (msvc["portable"] or sdk["portable"]):
        return {}
    if base.get("INCLUDE") and base.get("LIB") and not portable_microsoft_only(base):
        return {}
    include = os.path.join(sdk["folder"], "Include", sdk["version"])
    lib = os.path.join(sdk["folder"], "Lib", sdk["version"])
    return {
        "INCLUDE": os.pathsep.join([os.path.join(msvc["folder"], "include")]
                                   + [os.path.join(include, d) for d in ("ucrt", "shared", "um", "winrt")]),
        "LIB": os.pathsep.join([os.path.join(msvc["folder"], "lib", "x64"), os.path.join(lib, "ucrt", "x64"),
                                os.path.join(lib, "um", "x64")]),
        "VCToolsInstallDir": msvc["folder"] + os.sep,
        "WindowsSdkDir": sdk["folder"] + os.sep,
        "WindowsSDKVersion": sdk["version"] + os.sep,
    }


# --- Fetching Microsoft's packages ------------------------------------------------------------------------------------
#
# Method "packages" (the default) reads the same lists Microsoft's installer reads and downloads the same files from
# Microsoft's servers:
#
#   MSVC_CHANNEL                the channel list of Visual Studio 2022; its entry
#                               Microsoft.VisualStudio.Manifests.VisualStudio names the package list (VisualStudio.vsman)
#   the package list            every package with the address, size and SHA-256 of each of its files
#
# Each file is checked against the SHA-256 in the package list before it is unpacked. The two lists themselves are
# accepted when they come over https from a Microsoft host (Microsoft's servers send the package list in another
# byte form than the one the channel list has a checksum for, so that checksum cannot be used).
#
# The channel is followed as it is, so a run takes the newest 14.x compiler libraries of Visual Studio 2022. What
# was fetched is recorded in <tools>/msvc/microsoft.json.
#
#   MAINTAINER: decide whether to follow the channel (security fixes arrive by themselves) or to pin one package list
#   by its address (every player gets the same files). MSVC_MANIFEST_URL below pins it when it is not None.
#
# The compiler libraries are Visual Studio packages (.vsix, a zip whose files are under Contents/). The Windows SDK
# is a set of Windows Installer files (.msi) with their cabinets; "msiexec /a" unpacks one into a folder, installs
# nothing and needs no administrator rights.

MSVC_CHANNEL = "https://aka.ms/vs/17/release/channel"
MSVC_MANIFEST_URL = None
MSVC_BOOTSTRAPPER = "https://aka.ms/vs/17/release/vs_BuildTools.exe"
# The licence of Visual Studio Build Tools 2022, as the channel list gives it for the product
# Microsoft.VisualStudio.Product.BuildTools.
MSVC_LICENSE_URL = "https://go.microsoft.com/fwlink/?LinkId=2179911"
MICROSOFT_HOSTS = ("microsoft.com", "aka.ms", "visualstudio.com")
# The packages of the newest toolset "Microsoft.VC.<version>.": Microsoft's compiler and linker for x64 (they sit
# beside the libraries in an installed copy, and clang reads the compiler's version there), their English messages,
# the C++ headers, the x64 libraries, and the runtime DLLs the kit's own tools need to start. The libraries come in
# two packages: CRT.x64.Desktop has the static runtime, CRT.x64.Store has the import libraries of the DLL runtime
# (msvcrt.lib, msvcprt.lib, vcruntime.lib), which the game links.
MSVC_PACKAGES = ("Tools.HostX64.TargetX64.base", "Tools.HostX64.TargetX64.Res.base", "CRT.Headers.base",
                 "CRT.x64.Desktop.base", "CRT.x64.Store.base", "CRT.Redist.X64.base")
MSVC_TOOLSET = re.compile(r"^Microsoft\.VC\.(\d+(?:\.\d+)+)\.Tools\.HostX64\.TargetX64\.base$", re.I)
SDK_PACKAGE = "Win11SDK_10.0.26100"
# The headers and x64 libraries of the Windows SDK, and the universal C runtime. The build links no ATL or MFC.
SDK_MSIS = ("Universal CRT Headers Libraries and Sources-x86_en-us.msi",
            "Windows SDK for Windows Store Apps Headers-x86_en-us.msi",
            "Windows SDK for Windows Store Apps Headers OnecoreUap-x86_en-us.msi",
            "Windows SDK for Windows Store Apps Libs-x86_en-us.msi",
            "Windows SDK Desktop Headers x86-x86_en-us.msi",
            "Windows SDK Desktop Headers x64-x86_en-us.msi",
            "Windows SDK Desktop Libs x64-x86_en-us.msi",
            "Windows SDK OnecoreUap Headers x86-x86_en-us.msi",
            "Windows SDK OnecoreUap Headers x64-x86_en-us.msi")
SDK_CAB = re.compile(rb"[0-9a-fA-F]{32}\.cab")
# What method "installer" asks Microsoft's installer for.
INSTALLER_COMPONENTS = ("Microsoft.VisualStudio.Workload.VCTools",
                        "Microsoft.VisualStudio.Component.VC.Tools.x86.x64",
                        "Microsoft.VisualStudio.Component.Windows11SDK.26100")
# Rounded up, for the free-space check. Measured on 2026-12-20: 112 MB of compiler packages and 196 MB of SDK files
# to download (37 of the SDK package's files), 0.95 GB unpacked; the downloads and a partial copy are there at once.
MICROSOFT_BYTES = 2 * 1000 ** 3
METHODS = ("packages", "installer")


def fetch_json(url, label):
    """A JSON list from a Microsoft host."""
    request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            if not on_hosts(response.geturl(), MICROSOFT_HOSTS):
                raise ValueError("it came from {}, which is not a Microsoft host".format(response.geturl()))
            return json.loads(response.read().decode("utf-8-sig"))
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise BootstrapError("{} could not be read from {}: {}".format(label, url, e))


def package_list():
    """Microsoft's package list of Visual Studio 2022 (about 20 MB of JSON)."""
    url = MSVC_MANIFEST_URL
    if not url:
        channel = fetch_json(MSVC_CHANNEL, "Microsoft's channel list")
        for item in channel.get("channelItems", []):
            if item.get("id") == "Microsoft.VisualStudio.Manifests.VisualStudio" and item.get("payloads"):
                url = item["payloads"][0]["url"]
        if not url:
            raise BootstrapError("Microsoft's channel list names no package list")
    if not on_hosts(url, MICROSOFT_HOSTS):
        raise BootstrapError("the package list's address {} is not on a Microsoft host".format(url))
    return fetch_json(url, "Microsoft's package list")


def select_packages(manifest):
    """What to download: {"toolset", "msvc": [file], "sdk_version", "sdk": {name: file}} where a file is
    {"name", "url", "sha256", "size", "package"}. sdk holds every file of the SDK package by its bare name; the
    installer files in SDK_MSIS say which cabinets they need once they are downloaded."""
    packages = manifest.get("packages", [])
    toolsets = sorted({m.group(1) for m in (MSVC_TOOLSET.match(p.get("id", "")) for p in packages) if m},
                      key=version_tuple)
    if not toolsets:
        raise BootstrapError("Microsoft's package list has no x64 compiler toolset")
    toolset = toolsets[-1]

    def files(package):
        return [{"name": f["fileName"].replace("\\", "/").rsplit("/", 1)[-1], "url": f["url"], "sha256": f["sha256"],
                 "size": f.get("size", 0), "package": package["id"]} for f in package.get("payloads", [])]

    msvc = []
    for suffix in MSVC_PACKAGES:
        wanted = "microsoft.vc.{}.{}".format(toolset, suffix).lower()
        found = [p for p in packages if p.get("id", "").lower() == wanted
                 and (p.get("language") or "en-US").lower() in ("en-us", "neutral")]
        if not found:
            raise BootstrapError("Microsoft's package list has no package {}".format(wanted))
        msvc += files(found[0])
    sdk = [p for p in packages if p.get("id", "").lower() == SDK_PACKAGE.lower()]
    if not sdk:
        raise BootstrapError("Microsoft's package list has no package {}".format(SDK_PACKAGE))
    sdk_files = {f["name"]: f for f in files(sdk[0])}
    lacking_msis = [m for m in SDK_MSIS if m not in sdk_files]
    if lacking_msis:
        raise BootstrapError("the package {} has no {}".format(SDK_PACKAGE, ", ".join(lacking_msis)))
    return {"toolset": toolset, "msvc": msvc, "sdk_version": sdk[0].get("version"), "sdk": sdk_files}


def fetch_file(entry, folder):
    return fetch_checked(entry["url"], os.path.join(folder, entry["name"]), entry["sha256"], entry["name"],
                         MICROSOFT_HOSTS)


def cabinets(msi):
    """The names of the cabinet files a Windows Installer file reads: they are plain text inside it."""
    with open(msi, "rb") as f:
        return sorted({name.decode("ascii") for name in SDK_CAB.findall(f.read())})


# What Windows Installer's exit codes mean for an unpack, for the message of a failed one.
MSIEXEC_CODES = {1601: "the Windows Installer service could not be reached",
                 1603: "a fatal error while the files were copied; one known cause is a target folder reached through "
                       "a junction or a symbolic link",
                 1618: "another installation was running the whole time",
                 1619: "the installer file could not be opened",
                 1620: "Windows Installer could not open the installer file; one known cause is a path to it through a "
                       "junction or a symbolic link",
                 1632: "the temporary folder is full or cannot be reached"}


def unpack_msi(msi, dest):
    """The files of a Windows Installer package into dest ("msiexec /a": an administrative image, which copies files
    and installs nothing). Its cabinets are beside it. Both paths are given in their real form (real_path)."""
    msi, dest = real_path(msi), real_path(dest)
    command = 'msiexec.exe /a "{}" /quiet /qn TARGETDIR="{}"'.format(msi, dest)
    for attempt in range(10):
        r = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                           creationflags=quiet_flags())
        if r.returncode != 1618:  # 1618: another installation is running; Windows runs one at a time
            break
        time.sleep(15)
    if r.returncode != 0:
        raise BootstrapError("unpacking failed: msiexec ended with code {} ({}) while it unpacked {} into {}. "
                             "The download itself was complete and passed its checksum."
                             .format(r.returncode, MSIEXEC_CODES.get(r.returncode, "see Windows Installer's error "
                                                                                   "codes"),
                                     os.path.basename(msi), dest), "unpack")


def move_into_place(source, dest):
    if os.path.isdir(dest):
        shutil.rmtree(long_path(dest))
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    os.replace(source, dest)


def fetch_msvc_packages(selection, root, downloads):
    """The compiler libraries into <root>/VC."""
    partial = os.path.join(root, "vc.partial")
    if os.path.isdir(partial):
        shutil.rmtree(long_path(partial))
    for entry in selection["msvc"]:
        say("  {}: downloading ({:.0f} MB)".format(entry["package"], entry["size"] / 1e6))
        archive = fetch_file(entry, downloads)
        try:
            unpack_zip(archive, partial, 1, ("VC/",), unquote=True)
        except (OSError, zipfile.BadZipFile) as e:
            raise BootstrapError("{} could not be unpacked: {}".format(entry["name"], e))
    if not glob.glob(os.path.join(partial, "VC", "Tools", "MSVC", "*", "lib", "x64", "msvcrt.lib")):
        raise BootstrapError("Microsoft's packages did not unpack to VC/Tools/MSVC/<version>/lib/x64: their layout "
                             "changed")
    # vctip.exe is the helper Microsoft's linker starts to report telemetry. CMake's first test links with that
    # linker, and the helper then stays for minutes and keeps the tools folder in use. The linker works without it.
    for helper in glob.glob(os.path.join(partial, "VC", "Tools", "MSVC", "*", "bin", "Host*", "*", "vctip.exe")):
        os.remove(helper)
    move_into_place(os.path.join(partial, "VC"), os.path.join(root, "VC"))
    shutil.rmtree(long_path(partial), ignore_errors=True)


def fetch_sdk_packages(selection, root, downloads):
    """The Windows SDK's headers and x64 libraries into <root>/Windows Kits/10."""
    partial = os.path.join(root, "sdk.partial")
    if os.path.isdir(partial):
        shutil.rmtree(long_path(partial))
    os.makedirs(partial)
    folder = os.path.join(downloads, "winsdk")
    for name in SDK_MSIS:
        msi = fetch_file(selection["sdk"][name], folder)
        needed = [c for c in cabinets(msi) if c in selection["sdk"]]
        size = sum(selection["sdk"][c]["size"] for c in needed)
        say("  {}: downloading {} cabinets ({:.0f} MB)".format(name[:-4], len(needed), size / 1e6))
        for cab in needed:
            fetch_file(selection["sdk"][cab], folder)
        unpack_msi(msi, partial)
    kit = os.path.join(partial, "Windows Kits", "10")
    if not glob.glob(os.path.join(kit, "Include", "10.*", "um", "windows.h")):
        raise BootstrapError("the Windows SDK did not unpack to Windows Kits/10/Include/<version>: its layout "
                             "changed")
    # Only the x64 libraries are linked.
    for other in glob.glob(os.path.join(kit, "Lib", "10.*", "*", "*")):
        if os.path.basename(other).lower() in ("x86", "arm", "arm64"):
            shutil.rmtree(long_path(other), ignore_errors=True)
    move_into_place(kit, os.path.join(root, "Windows Kits", "10"))
    shutil.rmtree(long_path(partial), ignore_errors=True)


def acquire_packages(tools, status, keep_downloads=False):
    """Method "packages": the pieces status lacks, from Microsoft's servers into <tools>/msvc."""
    root = os.path.join(tools, "msvc")
    downloads = os.path.join(tools, "downloads", "microsoft")
    os.makedirs(root, exist_ok=True)
    say("  reading Microsoft's package list")
    selection = select_packages(package_list())
    record = {}
    try:  # a run that fetches one piece keeps the record of the other
        with open(os.path.join(root, "microsoft.json"), encoding="utf-8") as f:
            record = json.load(f)
    except (OSError, ValueError):
        pass
    record.update({"channel": MSVC_MANIFEST_URL or MSVC_CHANNEL, "license": MSVC_LICENSE_URL})
    try:
        if not status["msvc"]:
            fetch_msvc_packages(selection, root, downloads)
            record["msvc"] = {"toolset": selection["toolset"],
                              "files": {e["name"]: e["sha256"].lower() for e in selection["msvc"]}}
        if not status["sdk"]:
            fetch_sdk_packages(selection, root, downloads)
            record["sdk"] = {"package": SDK_PACKAGE, "version": selection["sdk_version"], "installers": SDK_MSIS}
    except OSError as e:
        raise BootstrapError("Microsoft's packages could not be unpacked into {}: {}".format(root, e))
    with open(os.path.join(root, "microsoft.json"), "w", encoding="utf-8") as f:
        json.dump(record, f, indent=1)
    if not keep_downloads:
        shutil.rmtree(long_path(downloads), ignore_errors=True)


def signed_by_microsoft(path):
    """Whether Windows accepts the file's signature and Microsoft signed it."""
    script = ("$s = Get-AuthenticodeSignature -LiteralPath $env:BO2_SIGNED_FILE; "
              "if ($s.Status -eq 'Valid' -and $s.SignerCertificate.Subject -match 'O=Microsoft Corporation') "
              "{ exit 0 } else { exit 1 }")
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                           env=dict(os.environ, BO2_SIGNED_FILE=path), stdin=subprocess.DEVNULL,
                           stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=300,
                           creationflags=quiet_flags())
    except (OSError, subprocess.SubprocessError):
        return False
    return r.returncode == 0


def acquire_installer(tools):
    """Method "installer": Microsoft's Build Tools installer, without its windows. It installs Visual Studio Build
    Tools for the whole PC, so Windows asks once for an administrator's consent."""
    downloads = os.path.join(tools, "downloads", "microsoft")
    os.makedirs(downloads, exist_ok=True)
    exe = os.path.join(downloads, "vs_BuildTools.exe")
    say("  downloading Microsoft's Build Tools installer")
    try:
        fetch(MSVC_BOOTSTRAPPER, exe, "vs_BuildTools.exe", MICROSOFT_HOSTS)
    except (urllib.error.URLError, OSError, ValueError) as e:
        raise BootstrapError("Microsoft's Build Tools installer could not be downloaded: {}".format(e))
    # The installer has no fixed version, so no checksum can be pinned: its Microsoft signature is checked instead.
    if not signed_by_microsoft(exe):
        os.remove(exe)
        raise BootstrapError("the downloaded Build Tools installer has no valid Microsoft signature: it was not run")
    command = [exe, "--quiet", "--wait", "--norestart", "--nocache"]
    for component in INSTALLER_COMPONENTS:
        command += ["--add", component]
    say("  installing Visual Studio Build Tools (Windows asks for an administrator's consent; this takes a while)")
    try:
        r = subprocess.run(command, stdin=subprocess.DEVNULL)
    except OSError as e:
        raise BootstrapError("Microsoft's Build Tools installer could not start: {}".format(e), "missing")
    if r.returncode not in (0, 3010):  # 3010: installed, and Windows wants a restart
        raise BootstrapError("Microsoft's Build Tools installer ended with exit code {} (1602: the consent was "
                             "refused)".format(r.returncode), "missing")


def acquire_microsoft(tools, status, accepted=False, method="packages", keep_downloads=False):
    """Fetches what detect_microsoft() found missing and returns the new status. Nothing is fetched when nothing is
    missing. accepted: the player agreed to Microsoft's licence (--accept-msvc-license); without it this raises
    BootstrapError of kind "missing" with the licence's address."""
    if not status["missing"]:
        return status
    say("  Microsoft's licence for these files: " + MSVC_LICENSE_URL)
    if not accepted:
        raise BootstrapError("; ".join(status["missing"]) + ". They can be fetched from Microsoft by this command: "
                             "read Microsoft's licence at {} and, when you accept it, run again with "
                             "--accept-msvc-license".format(MSVC_LICENSE_URL), "missing")
    if method == "installer":
        acquire_installer(tools)
    else:
        acquire_packages(tools, status, keep_downloads)
    status = detect_microsoft(tools)
    if status["missing"]:
        raise BootstrapError("after fetching Microsoft's files these are still missing: "
                             + "; ".join(status["missing"]), "missing")
    return status


def runtime_path(status):
    """The folder with the Visual C++ runtime DLLs of a portable copy, or None. On PATH it lets the kit's own tools
    start on a PC without the Visual C++ Redistributable."""
    msvc = status.get("msvc")
    return msvc["redist"] if msvc and msvc["portable"] and msvc.get("redist") else None


# --- Command line ----------------------------------------------------------------------------------------------------

def main(argv=None):
    p = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    p.add_argument("--tools", required=True, help="the folder the tools go to")
    p.add_argument("--only", help="comma-separated names (default: git,cmake,ninja,llvm,capstone)")
    p.add_argument("--portable-only", action="store_true",
                   help="fetch the pinned copies, and Microsoft's files, even when this PC has its own")
    p.add_argument("--no-download", action="store_true", help="only look for what is already there")
    p.add_argument("--allow-unverified", action="store_true", help="accept a download whose pin has no SHA-256")
    p.add_argument("--keep-downloads", action="store_true", help="keep the archives after unpacking")
    p.add_argument("--list", action="store_true", help="show the pinned versions and stop")
    p.add_argument("--accept-msvc-license", action="store_true",
                   help="you accept Microsoft's licence (" + MSVC_LICENSE_URL + "): fetch Microsoft's compiler "
                        "libraries and Windows SDK when none is installed")
    p.add_argument("--msvc-method", choices=METHODS, default="packages",
                   help="packages: Microsoft's files into the tools folder, no administrator rights (default); "
                        "installer: Microsoft's Build Tools installer, one administrator prompt")
    args = p.parse_args(argv)
    if args.list:
        for name, pin in PINS.items():
            say("{:9} {:9} {}".format(name, pin["version"], pin["url"]))
            say("{:19} sha256 {}".format("", pin["sha256"] or "NOT PINNED"))
        return 0
    need = tuple(n for n in (args.only or "git,cmake,ninja,llvm,capstone").split(",") if n)
    unknown = [n for n in need if n not in PINS]
    if unknown:
        p.error("unknown tool: " + ", ".join(unknown))
    tools = real_path(args.tools)
    if args.portable_only:
        os.environ[PORTABLE_ONLY_VARIABLE] = "1"
    try:
        if "python" in need:
            folder = ensure("python", tools, not args.no_download, args.allow_unverified, args.keep_downloads)
            say("  python {}: {}".format(PINS["python"]["version"], folder or "not found"))
        found = bootstrap(tools, need, not args.no_download, args.allow_unverified, args.portable_only,
                          args.keep_downloads)
    except BootstrapError as e:
        say("ERROR: " + str(e))
        return 1
    for name, value in environment(found).items():
        say("{}={}".format(name, value))
    status = detect_microsoft(tools)
    if status["missing"] and not args.no_download:
        try:
            status = acquire_microsoft(tools, status, args.accept_msvc_license, args.msvc_method,
                                       args.keep_downloads)
        except BootstrapError as e:
            say("ERROR: " + str(e))
            return 1
    for piece, label in (("msvc", "MSVC x64 tools"), ("sdk", "Windows SDK")):
        if status[piece]:
            say("  {}: {} {} (found through {})".format(label, status[piece]["folder"], status[piece]["version"],
                                                        status[piece]["source"]))
    for sentence in status["missing"]:
        say("  missing: " + sentence)
    missing = [n for n, s in found["sources"].items() if s == "missing"]
    return 1 if missing or status["missing"] else 0


if __name__ == "__main__":
    sys.exit(main())
