"""Build the standalone Windows renderer from a static FFmpeg SDK and CUDA headers/NVRTC."""
import argparse
import ctypes as ct
import os
from pathlib import Path
import shlex
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent


def compile_kernel(dll, arch):
    with os.add_dll_directory(str(dll.parent)):
        builtins = ct.WinDLL(str(next(dll.parent.glob("nvrtc-builtins64_*.dll"))))
        api = ct.WinDLL(str(dll))
        program = ct.c_void_p()

        def check(code):
            if code:
                raise RuntimeError(f"NVRTC error {code} for {arch}")

        check(api.nvrtcCreateProgram(ct.byref(program), (HERE / "compose.cu").read_bytes(),
                                     b"compose.cu", 0, None, None))
        try:
            flags = (ct.c_char_p * 2)(f"--gpu-architecture={arch}".encode(), b"--std=c++14")
            if api.nvrtcCompileProgram(program, len(flags), flags):
                length = ct.c_size_t()
                check(api.nvrtcGetProgramLogSize(program, ct.byref(length)))
                log = ct.create_string_buffer(length.value)
                check(api.nvrtcGetProgramLog(program, log))
                raise RuntimeError(log.value.decode(errors="replace"))
            kind = "PTX" if arch.startswith("compute_") else "CUBIN"
            size = ct.c_size_t()
            check(getattr(api, f"nvrtcGet{kind}Size")(program, ct.byref(size)))
            data = ct.create_string_buffer(size.value)
            check(getattr(api, f"nvrtcGet{kind}")(program, data))
            return data.raw
        finally:
            api.nvrtcDestroyProgram(ct.byref(program))


def build(ffmpeg, cuda, output):
    dll = next(p for p in (cuda / "bin").rglob("nvrtc64*.dll") if "alt" not in p.name)
    env = dict(os.environ, PKG_CONFIG_LIBDIR=str(ffmpeg / "lib/pkgconfig"))
    libs = subprocess.check_output(["pkgconf", "--static", "--libs", "libavformat", "libavcodec",
                                    "libavutil"], text=True, env=env)
    # Build with CUDA 11.7. Ada can use an Ampere cubin; newer architectures can JIT the PTX.
    arches = (52, 60, 61, 70, 75, 80, 86)
    with tempfile.TemporaryDirectory() as temporary:
        with (Path(temporary) / "kernels.h").open("w", encoding="ascii") as header:
            for name, arch in [("portable_ptx", "compute_52"), *((f"sm{a}", f"sm_{a}") for a in arches)]:
                data = compile_kernel(dll, arch)
                header.write(f"static const unsigned char {name}[] = {{\n")
                for i in range(0, len(data), 32):
                    header.write(",".join(map(str, data[i:i+32])) + ",\n")
                header.write("};\n")
            header.write("static const struct { int major, minor; const unsigned char* data; } kernels[] = {")
            for arch in arches:
                header.write(f"{{{arch//10},{arch%10},sm{arch}}},")
            header.write("};\n")
        output.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(["g++", "-std=c++17", "-O3", "-Wall", "-Wextra", "-s", "-static",
                        "-DEMBED_CUDA_KERNEL", "-I" + temporary, "-I" + str(ffmpeg / "include"),
                        "-I" + str(cuda / "include"), HERE / "render.cpp", *shlex.split(libs),
                        cuda / "lib/x64/cuda.lib", "-o", output], check=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ffmpeg", type=Path, required=True, help="SDK produced by build_ffmpeg.sh")
    parser.add_argument("--cuda", type=Path, required=True, help="CUDA 11.7 SDK with NVRTC and cuda.lib")
    parser.add_argument("--output", type=Path, default=HERE / "windows-x64/render.exe")
    args = parser.parse_args()
    build(args.ffmpeg.resolve(), args.cuda.resolve(), args.output.resolve())
