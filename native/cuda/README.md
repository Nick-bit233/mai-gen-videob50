# Windows NVIDIA 完整导出（实验性）

预编译的 `windows-x64/render.exe` 包含 CUDA 合成内核和精简的 FFmpeg 视频库。程序通过 NVIDIA 驱动调用 NVDEC 和 NVENC。音频和成片检查复用项目原有的 FFmpeg、FFprobe。Python 依赖沿用项目的 requirements。

在「生成完整视频」手动选择「NVIDIA 零拷贝（实验性）」。适用于 maimai 静态曲目背景，支持宽屏圆心识别、片头片尾和交叉淡化。素材需能在当前显卡上硬解为 8 位 NV12，输出需要 H.264 NVENC。支持 MP4/MOV、Matroska/WebM 中的 H.264、HEVC、VP9、AV1。10 位素材、旋转视频及需要自适应的短转场会回退到 CPU。已有编号片段时优先使用常规拼接来复用片段。

终端用户只需安装适配显卡的 NVIDIA 驱动。合成器先实际加载内核并编码一帧，再检查素材；硬解、编码或显存分配仍可能在导出途中失败。页面会显示原因，自动用较慢的常规 CPU 模式重新导出。临时文件在独立目录中，成片通过检查后再替换目标文件。

## 从源码构建

以下步骤仅用于重新编译。使用 MinGW-w64 x64 的 GCC、GNU make、pkgconf、Git Bash 或 MSYS2，以及带 NVRTC 的 CUDA 11.7 SDK。解压 [FFmpeg 7.1](https://ffmpeg.org/releases/ffmpeg-7.1.tar.xz) 和 [nv-codec-headers n11.1.5.3](https://github.com/FFmpeg/nv-codec-headers/releases/tag/n11.1.5.3)，在项目根目录执行：

```bash
MAKE=mingw32-make bash native/cuda/build_ffmpeg.sh path/to/ffmpeg-7.1 path/to/nv-codec-headers build/video-sdk
python native/cuda/build.py --ffmpeg build/video-sdk/sdk --cuda "C:/path/to/cuda"
```

标准 MSYS2 make 可省略 `MAKE=mingw32-make`。静态库和头文件安装在新建的 SDK 目录中。第二条命令重新编译内核并链接到 `windows-x64/render.exe`，也可通过 `--output` 指定输出文件。程序嵌入 SM 5.2、6.0、6.1、7.0、7.5、8.0、8.6 机器码，以及可由驱动即时编译的 PTX。Video Codec SDK 11.1 接口注明的 Windows 驱动下限为 471.41；整条路线还取决于内核、驱动和显卡的实际编解码能力。

FFmpeg 以 LGPL 2.1 或更新版授权编译，构建未启用 GPL 或 nonfree 选项。FFmpeg 的许可证及编解码器接口头文件声明随附于 `licenses/` 目录。项目自身的源代码沿用项目根目录中的许可证。
