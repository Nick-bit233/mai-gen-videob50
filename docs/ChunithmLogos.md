# 中二节奏定数图标

三个主题共用 [版本映射](../utils/chunithm_logos.py) 和 [透明 PNG 素材](../static/assets/images/Chunithm/ConstantDisplay/)。生成成绩图片时从本地读取，无需联网。

## 当前版本

2026-12-13 核对。国服曲库中的 `CHUNITHM X-VERSE` 对应国服本地化标志「中二节奏 2027」。日服和国际服按各自版本选择，不能共用同一个「最新」标志。

| 区服 | 默认版本 | 图片 | 版本与素材来源 |
| --- | --- | --- | --- |
| 国服 | 中二节奏 2027 | `logo_cn_2027.png` | [国服公告](https://www.bilibili.com/opus/1274090469149638696)，沿用 v1.2.8 素材 |
| 日服 | CHUNITHM Mate Plus | `logo_mate_plus.png` | [日服官网](https://chunithm.sega.jp/) · [导航栏图片](https://chunithm.sega.jp/$site/components/chuniNavi/logo.png?_=20261209.174556) |
| 国际服 | CHUNITHM Mate | `logo_mate.png` | [国际服官网](https://chunithm.sega.com/) · [导航栏图片](https://chunithm.sega.com/assets/img/common/logo.png) |

历史素材包括 [VERSE](https://chunithm.sega.jp/10th/_nuxt/chunithm_verse_logo.CYeC9Uul.png)、[X-VERSE](https://chunithm.sega.jp/10th/_nuxt/chunithm_xverse_logo.fGCt9ojV.png)（[世嘉十周年年表](https://chunithm.sega.jp/10th/)）和 [X-VERSE-X](https://vgmdb.net/release/38851)（[VGMdb 收录图片](https://media.vgm.io/releases/15/38851/38851-1764356112.png)）。CHUNITHM 标志归 SEGA 等相应权利人所有。来源链接用于溯源，不代表再分发授权。

## 选择规则

- 主题自定义图标优先。旧配置的内置 `logo_latest_mate.png` 自动跟随日服默认图标，保留用户自己的路径。
- 通过三服曲库导入或从曲库手动加谱时，记录所选服版本及用于对比的国服、日服版本。生成时优先用这些版本。国际服存档的对比栏左侧为国际服，右侧为日服。日服存档左侧为国服，右侧为日服。
- 旧记录缺少版本时使用相应区服的默认标志。明确记录了未知版本或找不到图片时显示区服文字。手动建谱、查分器原值和来源不明的存档定数保留文字标签。
- 选择「存档定数」可查看当前存档使用的定数，含手动修改。单独查看某服时，缺失的定数显示 `--`。

## 更新方法

1. 核对服务器公告及曲库 `versions`。如已有对应图片，可直接调整 `CURRENT` 中该服的默认版本。
2. 新版本请将透明 PNG 以新文件名放入素材目录，在 `LOGOS` 中登记，保留旧版本图片供历史存档使用。版本名会忽略大小写、空格、连字符、下划线及开头的 `CHUNITHM`，并将 `+` 转为 `PLUS`。国服本地化名称在 `version_key` 中维护。
3. 更新上表，运行 `python -m unittest discover -s tests -p test_chunithm_logos.py`，检查单栏及双栏成图。打包脚本会检查所有登记的 PNG 是否已纳入 Git。
