# 晨星键道协作规范

这份文件写给所有改动本仓库的人和自动化工具。动手前读完，改完后按最后一节自查。
它只写“必须遵守什么”，具体用法见 [README](README.md) 和 [CONTRIBUTING](CONTRIBUTING.md)。

## 1. 项目要做到什么

晨星键道是 Rime 上的键道6 方案。需求按下面的顺序取舍，排在前面的优先：

1. **打字不能出错、不能卡。** 按键到出候选的路径上不允许出现卡顿、崩溃和丢字。
2. **编码稳定。** 已有词条的编码和候选顺序就是用户的肌肉记忆，不能因为整理而改变。
3. **各平台行为一致。** 小狼毫、鼠须管、Fcitx5、同文、仓、元书、小小输入法用同一套方案和词库。
4. **维护自动化。** 上游词库、依赖、发版都由定时任务完成，失败要能自己恢复或者开 Issue。
5. **界面清楚。** 候选窗里的编码提示、序号、注释在浅色和深色主题下都要看得清。

和这五条冲突的“优化”不做。拿不准时选改动更小的方案。

## 2. 不能碰的东西

- `dicts/eosphoros/eosphoros.danzi.dict.yaml` 等单字表跟随上游，不改内容。
- 自动生成的文件不手改：`ice`、`en`、`wanxiang.*`、`rere.*`、`bible.cuv`、`bible.sigao`、
  四个非天主教宗派词库、`recipe/`、`fcitx5/` 主题、`mobile_themes/` 下的产物、README 里的统计表。
  要改就改生成器、清单或锁文件，再重新生成。
- 文件名和路径里不出现 `xmjd6`。
- CI 里的校验值、固定的 action 提交号、runner 版本（`ubuntu-24.04`）不随手改。
- 任何文件、提交信息、PR 描述和评论里都不写生成工具的署名、致谢或作者声明。

## 3. Lua 规范

`lua/eosphoros/` 下除 `common/eosphoros_gc.lua` 以外的模块都从上游 rime-txjx 三方合并而来
（映射见 `tools/txjx_adaptation_manifest.json`）。本地改动越分散，下次合并越容易冲突，所以：
只改确有问题的地方，改动集中、成块，不做纯风格的重排和重命名。

### 3.1 时间复杂度

- processor 每个按键都会执行，filter 和 translator 每个候选都会执行。这三条路径上的单次开销
  必须是 O(1) 或者 O(输入长度)，不允许和词库大小、历史记录条数成正比。
- 对候选流的处理要有上限。需要预读、暂存或排序候选时，数量必须受配置项或页大小限制
  （现有例子：`max_scan_candidates`、`max_deferred_candidates`、630 提示只查一页）。
- 循环里不做 O(n) 的表操作：不在循环里 `table.insert(t, 1, x)`、`table.remove(t, 1)`，
  不在循环里用 `..` 累加长字符串，改用下标追加和 `table.concat`。
- 按文本查表用哈希表，不用线性扫描。同一次输入里重复的查询要缓存，输入变化时清掉。

### 3.2 性能

- 配置只在 `init` 里读一次，存进 `env`。按键和候选路径上不调用 `config:get_*`。
- 按键和候选路径上不做文件读写，不调用 `os.date`、`os.time` 以外的系统函数；
  确实需要时按秒或按次数节流（参考 `typing_stats.lua` 的 `FLUSH_EVERY` 和日期缓存）。
- 热路径上不为每个按键、每个候选新建闭包和临时表；常用的库函数在文件顶部缓存成 local。
- 大的数据表（Emoji、OpenCC、天文数据）按需加载，用完通过 `eosphoros_cache_registry` 注册释放函数。
- 不在按键和候选路径上调用 `collectgarbage("collect")`；日常回收走 `common/eosphoros_gc.lua` 的分步回收，整体释放只由缓存注册表统一触发。
- 缓存必须有上限或者有明确的失效时机，不能随打字时间无限增长。

### 3.3 安全和健壮性

- 不使用 `os.execute`、`io.popen`、`os.exit`、`loadfile`、`package.loadlib`。
- `dofile` 只允许 `eosphoros_opencc_data.lua` 用来加载 `opencc/eosphoros/` 里随方案发布的数据表，路径不能来自输入。
- `load` 只允许出现在计算器里，并且必须同时满足：文本模式、独立的沙盒环境、
  指令数预算（`run_with_budget`）、不允许构造字符串、结果长度有上限。
- 用户输入当数据处理，不拼进模式串、路径和代码。要当模式用时先转义。
- 写用户数据（统计、自造词、状态文件）一律先写临时文件再改名，写失败时保留原文件。
  读文件时容忍缺失、空文件和格式不对的行。
- 路径只从 `rime_api` 给出的用户目录和共享目录拼出来，不接受输入里的路径。
- 前端差异通过 `common/eosphoros_platform.lua` 处理。调用可能不存在的 API 前先判断，
  notifier 连接必须在 `fini` 里断开。
- 不新增全局变量。模块之间通过 `require` 的返回值和 `env` 传状态。
- 一个模块出错不能让按键失效：回调里对外部调用用 `pcall` 包住，失败时退回透传。

### 3.4 资源占用和省电

输入法常驻后台，手机上还直接影响续航。下面几条和 3.1、3.2 一起看。

- CPU：没有按键就不干活。不用定时器、轮询和忙等，不为了“预热”在空闲时算东西。
  所有计算都由按键、候选翻页或开关变化触发，做完就返回。
  皮肤里按住连发（退格、方向键）用的定时器必须在松手时停掉。
- 内存：大表只在第一次用到时加载，并在 `eosphoros_cache_registry` 注册释放；方案切走或 `fini` 时要能全部放掉。
  不为了省一次查表把整本词库或整份 OpenCC 数据常驻在 Lua 里，词库查询交给 librime。
- 磁盘：打字过程中不逐键写盘。统计、自造词这类状态攒够次数或在 `fini` 时一次写入，写入用临时文件改名。
  不写日志文件，调试输出默认关闭。部署产物（`build/`、`*.userdb`）不进仓库也不进发布包。
- 网络：方案、Lua 和皮肤在输入时都不联网，不加载 `socket`、`http`、`ffi` 这类模块，也不上传任何输入内容。
  需要联网的只有 `tools/` 下的同步脚本和 CI，它们不随包分发。
- GPU 和绘制：候选窗和键盘皮肤只用纯色、细边框和小圆角。默认不开毛玻璃、半透明、大半径阴影和循环动画；
  按键反馈动画控制在 100 毫秒内且只播一次。夜色和极简两套在 OLED 屏上要保持深色或纯色大面积背景。
- 包体：发布包只带运行需要的文件。图片资源先压缩，删掉皮肤里用不到的图；词库三档（Lite、Standard、Full）
  让低配设备可以选小的。新增大文件前先看它在各平台包里的体积。

### 3.5 验证

改了 Lua 就要在 `tests/run.lua` 或对应的 `tests/*_test.lua` 里加用例，至少覆盖改动的那条路径。
涉及真实按键行为的，在 `tests/eosphoros.mira.test.yaml` 里加断言。

改动候选路径上的 filter 前后各跑一次 `tests/emoji_filter_benchmark.lua`（在仓库根目录用 Lua 5.4 以上运行），对比每键耗时。
2026-12-22 的基线：每页 5 个候选时每键约 40 到 65 微秒（同一台机器两次运行的范围），首次加载 Emoji 数据约 16 到 18 毫秒、1.8 MB。明显变慢的改动要说明原因。

## 4. 词库规范

### 4.1 格式

- 每行是 `词条<TAB>编码`，只有两列，行尾没有空白。说明写成单独的 `#` 注释行，不跟在词条后面。
- 编码只用小写字母和分号。词条用 NFC，不含零宽字符、控制字符和私用区字符。
- 文件用 UTF-8、LF，头部保留 `name`、`version`、`sort: original`。
- 词库都不带词频，候选顺序完全由导入顺序和文件内的行序决定，所以不随意调整行序和导入顺序。

### 4.2 收词

- 只收固定的词和专名。能自然拆开输入的句子、口号、聊天回复、机械拼接的短语不收。
- 不因为长就删药名、机构、行政区、文献和人物全名；确实要保留的长词写进 `tools/long_entry_allowlist.txt`。
- 宗教词条要有公开可查的来源，登记在 `tools/christian_traditions_sources.md`，不照抄词典释义和受版权保护的正文。
- 同一个 `词条 + 编码` 全库只出现一次。

### 4.3 编码

- 编码按键道6 规则由单字表推出。多音字按实际读音取码。
- 判断是不是错码，以上游 xmjd6-rere 当前仍在使用的编码为准。单字表辅助码模型算出来不一样、
  但上游还在用的，不算错码，不改。
- 新词只占空闲的合法编码，不挤掉已有候选，不为了塞进去自创飞键。没有空码就跳过。
- 导入顺序里排在后面的词库（上游同步来的、宗派的、补充的）必须避让排在前面的。

### 4.4 改完词库要做的事

本地维护的是 `cizu`、`fjcy`、`core`、`catholicism` 和几份清单（`*_2026.txt`）。改完按顺序运行，
让后面的词库重新避让：

```bash
python tools/optimize_local_collisions.py --write
python tools/build_christian_traditions.py --write
python tools/sync_upstream_dictionaries.py --write
python tools/update_readme_dictionary_stats.py --write
python tools/build_plum_recipes.py --write
```

`eosphoros.bible` 只读本地词库和单字表，不读同步产物；这个单向依赖不能反过来。

## 5. 方案配置和界面

- `eosphoros.schema.yaml` 里 `switches`、`engine/processors`、`engine/filters` 的顺序就是
  `eosphoros.custom.yaml` 里 `@N` 补丁的下标。增删或调序时同步更新 custom 文件里的下标和注释。
- `transcription`、`emoji`、`ascii_punct`、`melt_eng` 是给 rimetool 薄荷模板用的别名，保留。
  别名和原开关是“任一开启即生效”，所以别名的默认值必须是关。
- 每个开关都写明 `states` 和 `reset`。新开关的状态名要能看出开和关，不再新增“简约”这种含义不明的名字。
- 晨星三套主题（黎明、夜色、极简）在小狼毫、鼠须管、玉兔毫里用同一组颜色，Fcitx5 和手机主题由脚本生成。
  正文、注释、序号和各自背景的对比度不低于 4.5:1。
- 改了 `weasel.yaml`、`squirrel.yaml`、`rabbit_themes.yaml` 后运行 `python tools/build_fcitx5_themes.py`；
  改了 `mobile_themes/palettes.yaml` 后运行 `python tools/build_mobile_themes.py`。
- 快捷键、开关默认值、入口字母有变化时，同步改 README 的“日常使用”一节。

### 5.1 随包分发的皮肤

- 元书（`.cskin`）和仓（`.hskin`）的皮肤由 `tools/build_mobile_themes.py` 从固定版本的上游模板改出来：
  只换名字、配色、圆角和少量细节，不改布局和功能。模板的版本和校验值写在 `mobile_themes/palettes.yaml`。
- 对模板的每一处文本替换都走 `replace_anchor`。上游改了那段文字时构建直接失败并指出文件，不允许静默跳过。
- 皮肤里的按键可以打开链接，其中一些会带上剪贴板内容。允许的去向全部列在 `IOS_SKIN_URL_DESTINATIONS`，
  新增去向必须改这张表并说明用途。皮肤包内的路径不能是绝对路径或包含 `..`。
- 元书模板有新版本时 `check-reference-upstreams.yml` 会开 Issue。皮肤带有按键动作，所以由人审过再更新，不自动合并。
- 全平台共用一套色板，写在 `mobile_themes/palettes.yaml`（黎明、夜色、极简、极简夜）。极简夜是极简的深色版，黑底白字，凡是能跟随系统明暗的平台都要把两者配成一对。小狼毫、鼠须管、玉兔毫、fcitx5（含 Fcitx5 for Windows Next 的 `theme.toml`）、同文、
  fcitx5-android、小小输入法桌面和安卓、元书、仓的晨星皮肤都从这里取色。要调颜色先改色板，再同步各平台文件并重新生成，
  不在单个平台里另起颜色。浅色背景上当文字用的强调色取 `accent_strong`。小小桌面的“石墨”是额外的高对比皮肤，不在色板内。
- 各套皮肤的文字、副文字、强调色和所在背景的对比度不低于 4.5:1，按下、选中等状态也算。
  深色和浅色都要有，不能只做一种再靠系统反色。
- 工具栏、候选栏、预编辑栏和键盘区都要显式指定背景色，不留给系统默认。没指定的那一栏在深色模式下会变成黑底，和其余部分脱节。
- 皮肤只用纯色和包内自带的资源，不引用网络图片和字体；预览图跟着配色一起生成。

## 6. 工具和自动化

- Python 工具放在 `tools/`，每个生成器都提供 `--check`（只比对）和 `--write`（写入），结果必须可重复。
- 访问 GitHub API 一律带上环境里的 `GH_TOKEN`，并对网络抖动重试；读取上游文件走 `tools/upstream_sources.py`。
- 下载下来要执行或打包的东西必须有锁定的版本和校验值。
- 定时任务改动通过 `tools/publish_automation_pr.ps1` 发到固定分支，自检通过后自动合并；
  需要人判断的情况只开 Issue，不直接改文件。
- 工作流失败由 `automation-health.yml` 开 Issue，下次成功时自动关闭。不靠跳过检查来让 CI 变绿。

## 7. 提交前自查

```bash
pixi run check          # 行尾、全部测试、仓库校验、词库质量、生成一致性
pixi run lua tests/run.lua
git diff --check
```

没有 Pixi 时可以用 `python -m unittest discover -s tests -p 'test_*.py'` 加 `python tools/validate_repo.py`。
改了 Lua、词库、配置或主题，都要有对应的测试或检查覆盖；检查不通过不提交。

提交信息用 `类型: 说明` 的英文短句（`fix`、`dict`、`ci`、`docs`、`theme`、`lua`、`chore`），
正文写清楚原因和影响，不带任何署名尾注。
