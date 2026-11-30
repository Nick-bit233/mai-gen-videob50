# Windows NVIDIA 完整导出

预编译的 `windows-x64/render.exe` 包含 CUDA 合成内核和精简的 FFmpeg 视频库。程序通过 NVIDIA 驱动调用 NVDEC 和 NVENC。音频和成片检查复用项目原有的 FFmpeg、FFprobe。Python 依赖沿用项目的 requirements。

支持 maimai 静态曲目背景、成绩图、评论、片头片尾循环背景、交叉淡化及无转场导出。游戏视频需能硬解为 8 位 NV12。精简构建支持 MP4/MOV、Matroska/WebM 容器中的 H.264、HEVC、VP9。自动定位圆心的宽屏素材和自适应短转场使用原有导出流程。完成前的视频和图层保存在输出目录的独立临时子目录中。

## 从源码构建

以下步骤仅用于重新编译。使用 MinGW-w64 x64 的 GCC、GNU make、pkgconf、Git Bash 或 MSYS2，以及带 NVRTC 的 CUDA 13 SDK。解压 [FFmpeg 7.1](https://ffmpeg.org/releases/ffmpeg-7.1.tar.xz) 和 [nv-codec-headers n12.2.72.0](https://github.com/FFmpeg/nv-codec-headers/releases/tag/n12.2.72.0)，在项目根目录执行：

```bash
MAKE=mingw32-make bash native/cuda/build_ffmpeg.sh path/to/ffmpeg-7.1 path/to/nv-codec-headers build/video-sdk
python native/cuda/build.py --ffmpeg build/video-sdk/sdk --cuda "C:/path/to/cuda"
```

标准 MSYS2 make 可省略 `MAKE=mingw32-make`。静态库和头文件安装在新建的 SDK 目录中。第二条命令会重新编译 CUDA 内核并将其与 FFmpeg 一起链接到 `windows-x64/render.exe`。可以用同一命令重新链接修改过的 FFmpeg，或通过 `--output` 指定输出文件。原生程序嵌入了 SM 7.5、8.0、9.0、12.0 的机器码及供兼容驱动即时编译的 PTX。

FFmpeg 以 LGPL 2.1 或更新版授权编译，构建未启用 GPL 或 nonfree 选项。FFmpeg 的许可证及编解码器接口头文件声明随附于 `licenses/` 目录。项目自身的源代码沿用项目根目录中的许可证。
