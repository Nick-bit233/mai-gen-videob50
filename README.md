<img src="md_res/icon.png" width="256" alt="Icon">

# mai-gen-videob50(+chu) 分表视频生成器

自动从流媒体上搜索并构建你的舞萌DX / 中二节奏 Best分表视频

Auto search and generate your best videos of MaimaiDX / Chunithm

## ⭐号外！！！⭐

只有手机也想生成视频？设备性能差，生成视频太慢？

在线MBVGen视频云渲染服务现已上线！戳[这里](https://b50.maigen.qzz.io/)访问！

## 更新速览

`v1.3.0` 重要版本更新

新增功能：
- 全面支持三服定数对齐：导入查分时可选自动匹配国服、日服或国际服定数。您也可以后续在编辑页手动修改任意曲目的定数信息。
- 感谢[Swan416ya](https://github.com/Swan416ya)贡献的CHUNITHM MATE完整风格素材，现在切换至MATE风格将生成更好的成绩背景图。
- 中二节奏成绩图恢复版本图标，支持国服、日服和国际服。新存档按导入时的版本显示[对应图标](docs/ChunithmLogos.md)。

功能优化：
- 感谢[meownifold](https://github.com/meownifold)贡献的视频渲染加速功能：
    - 现在默认 CPU 完整导出将缓存成绩图与评论图层，合成速度显著提高，大多数场景可提速至30分钟以内。
    - 新增NVIDIA GPU实验性完整导出，在视频原素材和GPU驱动支持NVIDIA NVDEC编码的情况下，可进一步加速完整视频合成，最快可缩短至10分钟以内。
- 优化 Bilibili 谱面视频的下载问题：支持分段下载、自动跟随跳转和切换备用地址。
- 优化曲绘图像的获取问题。

UX优化：
- 下载和合成失败时，页面显示失败阶段及已知原因。请在“错误报告与硬件检查”页面提交对应的错误报告以供我们诊断。

`v1.2.8` 更新

- 查分器 OAuth 重构：现在水鱼和落雪均使用新版OAuth查分路径，筛选b50更加准确。详见 [OAuth 导入说明](docs/OAuthGuide.md)。
- 主题系统更新：
    - 现在片头、片尾背景音乐可分别上传 MP3/WAV 指定。
    - 新增 maimai MAGiCAL / chunithm MATE 视频主题与页面配色。
    - 中二成绩图片支持选择显示“国服 / 最新 / 定数对比”三种模式，请按照分表来源自行选配。
- 乐曲元数据更新：现支持至maimai MAGiCAL首日更新
- 现在支持通过外部excel表格批量导入自定义分表数据，包括曲绘图片。
- 现在，使用生成器期间出现异常时，您可从“错误反馈与上报”页面导出一份错误日志和系统自检报告并上传，提供该报告可以帮助开发者更好地定位视频编码器与硬件驱动问题。
- 修复若干和查分器相关的已知问题。

`v1.2.6` 更新
- 更新了部分图片素材，现在生成中二节奏模板将展示`中二节奏2027`和`CHUNITHM Mate`定数变动
- 缓存重复读取的视频帧，减少 30fps 素材输出 60fps 时的重复定位开销。
- 为Taichi GPU 片段合成增加 GPU 后端选择。
- 修复 Linux 下 AV1 谱面视频无法解码、生成黑屏却提示成功的问题；固定OpenCV和NumPy依赖以临时解决该问题（#123）。
- 修复Linux环境下，舞萌和中二成绩图片中游玩次数素材的大小写路径错误（#124）。

`v1.2.5` 开发版本更新

- ✨ **maimai 默认视频源启用数据库 Metadata**：现在maimai模式下，不再要求登录或配置 Bilibili 搜索，对于所有Master/Re:Master谱面和所有11+以上的Expert谱面可自动查找匹配视频链接，此功能可避免因登录失败或搜索错误而产生的视频寻找困难问题。YouTube 搜索和中二模式暂未支持数据库 Metadata，仍然保持旧版方案。
- 🛠️ **手动修正和覆盖**：如果数据源存在错误，或需要自定义非数据源覆盖的谱面，仍然可直接填写 BV/链接与分P来指定；覆盖已有缓存时先下载临时文件，成功后才替换旧文件。
- 🛠️ 若干bilibili api和GPU视频生成模式的问题修复。我们已经注意到上游bilibili api自2026年6月后不再维护，后续会将重心逐步从流媒体搜索转向可维护的元数据开发，减少对爬虫商业api的依赖。

---

## 快速开始

- 获取打包版本：**从右侧Release页面下载最新版本**。
- 您需要下载两个压缩包，运行环境包和本体分离，进行以下操作：
    - 下载本体压缩包（`maigen_release_v<版本号>.zip`）和运行环境包（`runtime_v<版本号>.zip`），并解压
    - 将**运行环境包**中的**全部文件**，复制到**本体包解压后的目录**，覆盖同名文件
    - 双击`start.bat`文件启动应用。
    - 请不要使用旧版本的runtime运行环境，其缺少新版本的依赖
- 请注意：**打包版本仅支持Windows10及以上操作系统**
- `macOS`/`Linux` 用户请使用源代码方式启动, Release 打包运行环境仅提供 Windows 版本。
- 首次启动时，如果没有立刻弹出浏览器窗口，请检查控制台，如果要求输入Email，请直接回车跳过即可。
- 遇到问题请参考[常见问题](#常见问题)一节。

> 如果你具有基本的计算机和python知识，可以独立（或者LLM辅助）完成环境配置和脚本操作，可以直接clone仓库代码，参考[安装说明](#安装说明（从源代码启动）)部分开始使用。

### 从 v1.2.8 升级并保留存档

**原存档可以直接使用，无需重新查分或逐个导入。** Windows 打包版建议在原目录升级，原有视频和自定义曲绘的路径也能保留。

1. 完全退出旧版，备份与 `st_app.py` 同目录的 `mai_gen_videob50.db`。如调整过全局设置，请一并备份 `global_config.yaml`。
2. 将旧的 `runtime` 文件夹改名为 `runtime_v1.2.8`，把 v1.3.0 本体包和运行环境包依次解压到原目录。覆盖同名程序文件，保留自己的 `global_config.yaml`，不要清空目录。
3. 双击 `start.bat`。首次打开数据库时会自动补齐新字段。切换到原游戏，用原用户名进入「管理已有存档」。

如果已将新版解压到其他目录，关闭两边的程序后，将旧版的 `mai_gen_videob50.db` 复制到新版 `st_app.py` 旁即可带入存档。**不要覆盖已有新存档的数据库**。视频、曲绘、生成的图片和自定义主题文件单独存放，移动目录后可能需要重新指定路径或生成图片。

旧存档保留原定数、Rating、顺序、评论和剪辑设置。中二节奏如需显示原定数，请选择「存档定数」。旧存档没有导入时的各服定数快照，区服展示会参考本地曲库。升级后请重新生成中二节奏成绩背景图片，再合成视频。

## 效果预览

- 用户界面（支持主题换色）

| <img src="md_res/home_maimai_PRI.jpg" width="240" alt="maimai Prism"> | <img src="md_res/home_maimai_CIR.jpg" width="240" alt="maimai Circle"> | <img src="md_res/home_chunithm_VER.jpg" width="240" alt="Chunithm Verse"> |
|:---:|:---:|:---:|
| maimai Prism | maimai  Circle | Chunithm Verse |

生成视频效果展示：
- [【舞萌2024/工具发布】还在手搓b50视频？我写了一个自动生成器！](https://www.bilibili.com/video/BV1bJi2YVEiE)

- [【中二节奏2026】小伙时隔半个月成功抵达虹分，这是他分表发生的变化](https://www.bilibili.com/video/BV1m9yVBfExq)

- [【v1.2.2数据源更新使用例】舞萌国际服又能生成B50视频了！](https://www.bilibili.com/video/BV1baV56REP1)

- 生成视频帧效果

| <img src="md_res/preview_maimai.png" width="400" alt="maimai Prism"> | <img src="md_res/preview_chunithm.jpg" width="400" alt="Chunithm"> |
|:---:|:---:|
| maimai  | Chunithm |


## 特性

### 查分器源支持情况

国服专属的查分器导入

- [x] [水鱼查分器](https://www.diving-fish.com/maimaidx/prober/)：OAuth 授权获取全部成绩。

- [x] [落雪查分器](https://maimai.lxns.net/)：OAuth 授权获取全部成绩。

1.2.8 舞萌默认筛选 **B50（旧曲 35 + 新曲 15）**，可选 **AP B50（AP/AP+，跨版本最多前 50 谱）**。用户名仅用于管理本地存档，不再支持用户名、好友码、个人 Token 查分。应用登记、配置和使用步骤见 [OAuth 导入说明](docs/OAuthGuide.md)。

以下为国际服/日服的数据导入，需要额外操作或借助其他工具。您可以在创建存档的页面或[点此查看国际服/日服数据获取插件使用教程](docs/DataImportGuide.md)）

- [x] 基于我们的书签工具(Mai-gen Booklet)导出的[国际服](https://maimaidx-eng.com/maimai-mobile/home/ratingTargetMusic/)/[日服](https://maimaidx.jp/maimai-mobile/home/ratingTargetMusic/) 官网成绩

- [x] Maimai DX NET的Rating对象乐曲页面： [国际服](https://maimaidx-eng.com/maimai-mobile/home/ratingTargetMusic/)/[日服](https://maimaidx.jp/maimai-mobile/home/ratingTargetMusic/) 

- [x] [DXrating](https://dxrating.net/rating)：支持国服/国际服/日服

以下为非官方游玩渠道的数据导入。

- [x] MuNET导出的成绩数据JSON

### 已实现特性

- [x] 可交互的全流程界面（streamlit）

- [x] 支持一键更换页面主题配色

- [x] 更好的存档系统，可以保存多个历史副本，已经对应媒体信息

- [x] 支持自行筛选分表数据、自定义视频生成的列表（支持自动获取AP B50）

- [x] 支持自定义视频背景图片、字体和字号等个性化功能

- [x] 支持中二节奏B30视频生成

---

## 安装说明（从源代码启动）

1. 安装python环境和依赖，推荐使用 `conda`。注意，python版本需要3.10以上。

    ```bash
    conda create -n mai-chu-gen-video python=3.10
    conda activate mai-chu-gen-video
    ```

2. 从 requirements.txt 安装依赖

    ```bash
    pip install -r requirements.txt
    ```
    > GPU 加速推荐 Python 3.10–3.12，使用 `python -m pip install -r requirements-gpu.txt` 安装已验证的组合。Linux 的 AV1 解码需要 OpenCV 4.14.0.94；请不要将其自动升级到 5.0.0 以上。

3. 安装ffmpeg（如果从Release包中下载，则无需此步骤）：

    - Windows:

        从 [CODEX FFMPEG](https://www.gyan.dev/ffmpeg/builds/) 下载 `ffmpeg-release-essentials.zip` 文件，解压文件到你的电脑上的任意目录后，将 `bin` 目录所在路径添加到系统环境变量中。

    - Linux:

        使用`sudo apt-get install ffmpeg`安装ffmpeg。

    - macOS:

        推荐先安装 [Homebrew](https://brew.sh/)，然后执行 `brew install ffmpeg`。

        如果后续需要使用 ffmpeg-concat 的高级转场模式，还需要额外安装 Node.js：`brew install node`

4. 使用下面的命令启动streamlit网页应用

    ```bash
    streamlit run st_app.py
    ```
    在网页运行程序时，请保持终端窗口打开，依照页面指引使用即可

    > macOS/Linux 建议直接使用当前虚拟环境对应的解释器执行依赖安装，例如：`python -m pip install -r requirements.txt`

---

## 常见问题

### 安装环境相关

- 出现`ModuleNotFoundError: No module named 'moviepy'`等报错

    请检查你是否已经配置好3.10版本以上的python环境，并安装了`requirements.txt`中的所有依赖。

- 出现类似如下的报错：

    ```
    OSError: [WinError 2] The system cannot find the file specified

    MoviePy error: the file 'ffmpeg.exe' was not found! Please install ffmpeg on your system, and make sure to set the path to the binary in the PATH environment variable
    ```

    请检查你的python环境和`ffmpeg`是否安装正确，确保其路径已添加到系统环境变量或项目根目录中。

### 图片生成相关

- 所有曲目的成绩图片生成时都没有曲绘：

    在首页检查三服曲库更新后重新生成成绩图片。程序自动尝试已发布的 OSS 镜像和备用来源。首页配置的代理也用于在线曲绘请求。所有来源都失败时会列出使用默认封面的曲目；可在自定义分表编辑页为这些曲目上传本地曲绘。

### 视频抓取相关

- 搜索视频步骤中，扫码登录后出现如下报错：

    <img src="md_res/qa_6.jpg" width="400" alt="qa6">

    请检查任务栏是否有未关闭的二维码扫描窗口，如果有，关闭该窗口后尝试重新开始搜索。如果弹出了新的二维码窗口请重新扫描登陆。如果没有，请尝试重新整个程序重试。

- 搜索和下载视频时出现大量失败信息：

    <img src="md_res/qa_5.jpg" width="400" alt="qa5">

    这通常意味着您的网络环境在调用api时遇到风控问题。请查看控制台是否有有如下输出。

    - 使用youtube下载器时，被风控将输出如下错误：

    ```
    This request was detected as a bot. Use use_po_token=True to view. 
    ```
    说明你使用的ip地址可能被youtube识别为机器人导致封禁，最简单的办法是尝试更换代理ip后重试。

    如果更改代理仍然无法解决问题，请尝试配置`PO_TOKEN`或`OAUTH_TOKEN`后抓取视频，参考[使用自定义OAuth或PO Token](docs/UseTokenGuide.md)。

    如果仍然被风控请考虑使用 YouTube Data API v3 进行搜索（更稳定可靠）

        - 前往youtube平台申请个人API Key
        - 在"搜索谱面确认视频信息"页面，勾选"使用 YouTube Data API v3 搜索"并填入你的 API Key

    - 使用bilibili下载器时，被风控将输出如下错误：

    ```
    搜索结果异常，请检查如下输出：'v_voucher': 'voucher_xxxxxxxxx-xxxx-xxxx-xxxx-xxxxxxxx'
    ```
    说明你未使用bilibili账号登录，或登录后遭到风控。

    请尝试登陆账号、更换网络运营商（ISP）后重试。若仍出现此问题，目前没有较好的解决办法，请考虑等待24h后再试。

    PS：您也可以跳过自动搜索步骤，使用页面中提供的快捷跳转链接，手动在浏览器中搜索视频，将链接粘贴到输入框中。

- 网络链接问题

    下载视频过程中出现RemoteProtocolError或SSLEOFError异常，或http超时报错：

   - RemoteProtocolError
    ```
    httpx.RemoteProtocolError: peer closed connection without sending complete message body
    ```
    - SSLEOFError / urlopen error

    ```
    <urlopen error [Errno 2] No such file or directory>
    ```

    ```
    ssl.SSLEOFError: EOF occurred in violation of protocol (_ssl.c:2423)
    ```

    通常只是网络波动，重新尝试搜索/下载即可。

### 配置填写相关

- Q：加载页面4-1时，提示 "找不到对应的图片/视频文件" 

    如果您在完成视频生成前清理了本地下载的缓存文件，可能出现此问题

    解决方法：
    - **刷新页面**：最简单的方法是刷新当前页面，重新加载媒体文件
    - **检查文件路径**：确认视频文件确实存在于本地，且路径正确
    - **重新下载视频**：如果文件确实丢失，请返回第1步重新生成图片，或第3步重新下载视频

- Q：我不小心更新了B50/B30数据，但是我还想要使用旧的数据生成视频

    - 您在每次查询查分器数据时会自动新建存档，只需在首页加载历史存档继续编辑即可。
    

### 视频生成相关

- Q：**视频生成过程中中断，报错中出现如下内存错误**

    <img src="md_res/qa_4.jpg" width="500" alt="qa4">

    ```
    _ArrayMemoryError: Unable to allocate xxx MiB for an array with shape (xxx, xxx, 3) and data type float64
    ```

    这通常是由于ffmpeg没有被分配足够的内存导致的，由于完整生成模式需要一次缓存约50段视频的图像张量，且默认分辨率为高清，部分设备可能会出现内存瓶颈。

    请考虑：
    
    - 清理系统运行内存，关闭暂时不使用的后台程序后重试。
    - 缩减片段的预览时长，或降低视频分辨率（不推荐，可能导致文字错位）。
    - 增加系统的虚拟内存（请参考：[如何设置虚拟内存](https://www.bilibili.com/video/BV1a142197a9)），建议可以调整至32GB以上。

- Q：视频生成速度缓慢

    Windows x64 的 NVIDIA 用户可在「生成完整视频」手动选择「NVIDIA 零拷贝（实验性）」，并选 P4（均衡）或 P1（速度优先）。适用于 maimai 静态曲目背景和显卡可硬解的 8 位 H.264、HEVC、VP9、AV1。导出可能因驱动、显存或素材失败，页面会显示原因并改用较慢的 CPU 模式。使用随包程序无需安装 CUDA Toolkit。[兼容条件与构建说明](native/cuda/README.md)

    输出目录已有编号片段时，默认复用这些片段。勾选「强制覆盖」可从原始素材直接生成成片。逐段导出、低内存模式、动态曲目背景和需要自动识别圆心的宽幅素材使用原有渲染流程。

    如果未启用 GPU 加速，本工具的性能瓶颈主要是 CPU 性能。建议在 `global_config.yaml` 中设置 `USE_GPU_ACCEL: true` 或在「合成完整视频」页面勾选 GPU 加速以显著提升渲染速度。
    
    如果您的设备不支持 GPU 加速，则仅能使用CPU渲染，具体时间将取决于您的CPU性能。如用时过长，请考虑缩减视频时长，或降低视频分辨率（不推荐，可能需要手动调整字号以防止文字错位）

- Q：视频生成过程中中断，并提示无法读取某视频文件

    ```
    ffmpeg_read: ...\videos\downloads\xxx-x-xx.mp4, 3 bytes wanted but 6 bytes read at frame index 0 (ouf of a total of xx frames) 0.00 sec, Using the last valid frame instead.
    ```

    请检查错误信息中输出的视频名称（如`xxxx-x-xx.mp4`），在`./videos/downloads`文件夹下检查是否存在该文件，且该视频是否可以正常播放。

    如果该视频无法播放，可能意味着下载过程中视频损坏。请删除该视频文件，重新进入第3步下载。
    
    如果重新下载后依然得到损坏的视频，那么该视频的在线媒体流可能存在问题，请考虑回到第2步，更换其他链接源。
    
    > 您还可以考虑在4-1页面中手动上传本地文件，以替换无法解码的流媒体文件。

- Q：生成视频最后出现如下控制台错误

    ```
    if _WaitForSingleObject(self._handle, 0) == _WAIT_OBJECT_0:
                        ^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^^
    OSError: [WinError 6] 句柄无效。
    ```

    这是因为ffmpeg没有正常关闭视频文件导致的，但该问题不影响最终视频生成，可以忽略。
---

## 参数与配置文件结构

如果你有兴趣贡献本仓库，或是希望了解本工具的详细结构，请参考以下内容。

### 全局应用参数的解释

在 `global_congfig.yaml` 文件可更改本应用的所有外部配置：

- `DOWNLOAD_HIGH_RES` ：设置为是否下载高分辨率视频（开启后尽可能下载1080p的视频，否则最高下载480p的视频），默认为`true`。

- `NO_BILIBILI_CREDENTIAL` ：使用bilibili下载器时，是否禁用bilibili账号登录，默认为`false`。

- `USE_CUSTOM_PO_TOKEN, USE_AUTO_PO_TOKEN, USE_OAUTH, CUSTOMER_PO_TOKEN` ：设置使用youtube下载器抓取视频时的额外验证Token。

- `USE_YOUTUBE_API` ：是否使用 YouTube Data API v3 进行搜索，默认为`false`。推荐设置为`true`以获得更稳定的搜索体验。

- `YOUTUBE_API_KEY` ：YouTube Data API v3 的 API Key。如果`USE_YOUTUBE_API`为`true`，需要填写此字段。

- `SEARCH_MAX_RESULTS` ：设置搜索视频时，最多搜索到的视频数量。

- `SEARCH_WAIT_TIME` ：设置搜索和下载视频时，每次调用API后等待的时间，格式为`[min, max]`，单位为秒。

- `VIDEO_RES` ：设置输出视频的分辨率，格式为`(width, height)`。

- `VIDEO_TRANS_ENABLE` ：设置生成完整视频时，是否启用视频片段之间的过渡效果，默认为`true`，会在每个视频片段之间添加过渡效果。

- `VIDEO_TRANS_TIME` ：设置生成完整视频时，两个视频片段之间的过渡时间，单位为秒。

- `USE_ALL_CACHE` ：生成图片和视频需要一定时间。如果设置为`true`，则使用本地已经生成的缓存，从而跳过重新生成的步骤，推荐在已经获取过数据但是合成视频失败或中断后使用。如果你需要从水鱼更新新的b50数据，请设置为`false`。

- `ONLY_GENERATE_CLIPS` ：设置为是否只生成视频片段，如果设置为`true`，则只会在`./videos/{USER_ID}`文件夹下生成每个b的视频片段，而不会生成完整的视频。

- `CLIP_PLAY_TIME` ：设置生成完整视频时，每段谱面确认默认播放的时长，单位为秒。

- `CLIP_START_INTERVAL` ：设置生成完整视频时，每段谱面确认默认开始播放的时间随机范围，格式为`[min, max]`，单位为秒。


## 鸣谢

- [舞萌 DX 查分器](https://github.com/Diving-Fish/maimaidx-prober) 提供数据库及查询接口

- [落雪查分器](https://maimai.lxns.net/) 提供中二节奏数据接口

- [Dxrating](https://github.com/gekichumai/dxrating) 在线网页查分工具

- 舞萌日服及国际服定数来自 [DXRating](https://dxrating.net/developers)。中二国际服曲库来自 [ChuniMaru](https://chunimaru.fuwamofu.net/api)，日服数据参考 [CHUNITHM 官方曲目](https://chunithm.sega.jp/music/) 和 [ChuniSupport](https://docs.chunisupport.net/api/compat-reiwa/)。各平台的封面与游戏素材权利归原权利人所有。

- [otoge DB](https://github.com/zvuc/otoge-db) Online DB viewer for songs in Ongeki, Chunithm, maimai

- 中二落雪查分器支持，YouTube Data API v3和部分界面重构支持，由[caiccu](https://github.com/CAICCU)参与贡献

- 中二视频渲染改进分支，由[〖天蓝〗](https://github.com/MetallicAllex)制作，您仍然可以使用此分支以获得由其开发的特色功能，查看[这里](https://github.com/MetallicAllex/chu-gen-videob30/tree/get_userdata_FC)

- [Tomsens Nanser](https://space.bilibili.com/255845314) 提供图片生成素材模板以及代码实现

# Credits

- This repository fetches Unicode-defined emoji from [twemoji](https://github.com/jdecked/twemoji?tab=readme-ov-file)

---
