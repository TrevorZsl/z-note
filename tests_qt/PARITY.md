# 新旧对照

## 阶段 1 已对齐

- 字体、行高、换行位置、勾选框、删除线、工具栏和底栏坐标。200% 缩放下抽查 40 行混排文本、30 个窗口宽度：不含 emoji 的行换行全部一致，行高误差为 0。
- 删除收起、滚轮、拖动排序、圆角选区、边缘渐隐、整份快照撤销、输入法组词与取消。
- 八方向拉伸沿用 `ResizeSurface`。五个方向连续拉伸时逐帧抓屏，对侧边和内容偏移为 0。

## 阶段 2 已对齐

- 双栏 720 宽、200% 缩放下，正文区、按钮、标题、行高、换行、分隔线、右键菜单和提示的坐标与旧版相同。
- 标题原地改名、组词时变宽、取消组词恢复原标题；双栏切换、栏归属与原宽度还原、跨栏拖动、两栏共用撤销。
- 置顶置底互斥、置底便签不随 Win+D 消失、临时前移、单张与批量淡入淡出及中途反向。
- 托盘、三个全局快捷键、新建、删除进回收站、清除已完成进归档、保存失败不动数据、旧数据迁移、启动恢复。

### 旧测试与新测试的对应（按行为分组）

| 旧测试涉及的行为 | 新检查 |
|---|---|
| `column_*`、`two_column_*`、`collapsed_*` | `ColumnTests` |
| `cross_column_*` | `ColumnTests`，真实鼠标跨栏拖动 |
| `title_*` | `TitleTests`，真实拼音输入 |
| `context_menu_*`、`convert_menu_*`、`delete_menu_*`、`copy_all_*` | `MenuTests`、`ColumnTests`，新旧截图 |
| `layer_buttons_*`、`startup_display_*` | `LayerTests`、`AppTests` |
| `bottom_*` | 真实窗口实测：两张置底便签经过 Win+D、最小化全部和还原后仍在桌面上；资源管理器重启未查 |
| `legacy_*`、`old_opacity_*`、`delete_moves_*`、`clear_*` | `MigrationTests`、`AppTests`；从回收站恢复随阶段 4 |
| `native_*`、`buffer_*`、`edge_fade_*` 中的控件复用和原生缓冲区 | 仅针对 Tk 内部实现，不适用 |

设置、回收站和更新的旧测试随对应阶段补齐。

## 阶段 3 已对齐

- 20 张便签、200% 缩放下，主入口、15 个书签、一键隐藏按钮、提示和右键菜单的坐标与旧版相同。
- 展开 0.21 秒、收起 0.16 秒、悬停伸出 0.10 秒、滚动 0.12 秒，曲线相同，中途反向从当前位置开始。
- 单张显示或隐藏朝书签方向偏移至多 24px；收起、跨屏或便签超出工作区时原地淡入淡出。
- 排序、空白便签编号、拖动主入口、空状态提示、关闭收纳后前移一秒再回到原层级。

| 旧测试（test_side_dock） | 新检查 |
|---|---|
| 展开、收起、底部上移、主入口拖动 | `DockTests`，真实鼠标 |
| 书签悬停、点击、标签、编号、右键删除、提示 | `DockTests`，真实鼠标，新旧截图 |
| 排序、滚动、最多 15 个、边缘裁切 | `DockTests`，真实鼠标 |
| 一键隐藏、收纳开关与快速切换、重启 | `DockTests` |
| 跨显示器动画 | 未检查，需要多显示器 |
| 设置窗口与回收站还原相关 | `SettingsTests`、`HistoryTests` |

## 阶段 4：设置、回收站与更新

在同一份数据上逐个状态对比坐标和截图（200% 默认字体，另查 100%、150% 和微软雅黑）：

- 200% 默认字体下，设置窗口各状态的控件坐标与旧版相同。
- 回收站工具栏按钮矮 1px，其下内容随之上移 1px；微软雅黑和 150% 缩放下个别控件差 1 至 6px，来自两套框架的字体行高和字宽取整。
- 真实鼠标和键盘：字体菜单、滑杆、快捷键录制与生效、拖动窗口、列表滚动、还原、批量勾选、确认框默认“取消”、最小化后重开。

| 旧测试 | 新检查 |
|---|---|
| test_update_ui 的状态、取消、错误、清理、限频 | `UpdateTests`；布局看新旧坐标和截图 |
| test_app_lifecycle 的更新安装 | `UpdateTests` |
| test_app_lifecycle 的启动项修复 | 未写入真实注册表，随阶段 6 在安装版上检查 |
| test_fonts 的字体切换和菜单 | `SettingsTests`，真实鼠标 |
| 快捷键录制、冲突、替换、重置 | `HotkeyTests`，真实键盘 |
| 滑杆、窗口拖动、缩放适配 | `SettingsTests`，真实鼠标 |
| 回收站分组、同名、批量、还原、保存失败 | `HistoryTests` |
| 回收站预览排版、双栏、勾选框居中 | 新旧坐标和截图 |
| 复用行控件等 Tk 内部实现 | 不适用 |

## 阶段 5：macOS（未验收）

没有 Mac 真机，只在构建机上检查启动、测试、截图和打包。以下全部未经真人操作：动效手感、拉伸、输入法、触控板、多显示器、桌面空间、刘海屏和 Intel 机型。

- 数据放在 `~/Library/Application Support/z-note`；全局快捷键默认 ⌃⌥，正文转换默认 ⌘⇧L。
- “微软雅黑”对应苹方，经典宋体用 Times New Roman 和系统宋体，不附带微软字体。
- 更新只提供发布页链接，没有安装包。
- 应用不在前台时，系统可能不发送鼠标移过的通知，书签和工具栏的悬停效果要等真机确认。

## 阶段 6：Windows 打包（2.3.0 起为正式版）

- `scripts/package.ps1 -Installer` 打包新版，发版流程同样使用新版；旧版源码仍保留在 `main.py`，不再打包。
- 单实例沿用互斥量 `z-note-singleton-mutex` 和原提示文字；用 `--data-dir` 运行时按目录另起互斥量，不影响正在使用的 z-note。打包后的程序不再要求 `--data-dir`。
- `-TestBuild` 生成的测试安装包换用独立的标识、互斥量、目录和快捷方式，可以在装有正式版的电脑上测试。
- 2026-12-15 在隔离目录实测：旧版安装、覆盖升级到新版、新版读取并保存、退回旧版读取、卸载，都正常，数据保存前后一致。
- 实测（同一台电脑，单文件包）：安装包 65.6 MB → 83.2 MB；启动到显示便签约 4～5 秒，两版相近；内存约 76 MB → 99 MB。
- 2026-12-15 在隔离目录实测：2.2.15 用自身的更新安装代码静默升级到 2.3.0，自动启动新版，便签、设置和更新前备份都保留。
- 未验证：从正式发布源下载 2.3.0（发布后才能测）、安装后真实开机自启。

## 历史问题复查（2026-12-15）

按全部提交记录逐条复查，自动部分在 `test_regressions.py`，需要真人操作的在 [手动验收清单](手动验收清单.md)。发现并修复：

- 组词途中点“＋”，拼音会跑到新待办里。
- 标题还没按回车就点删除或清除已完成，新标题丢失（旧版同样没有先提交标题）。
- 便签或收纳入口激活时按 Alt+F4，窗口消失但状态仍是“显示”。
- 滚动后拖动手柄停在已经移走的行上。

## 已知差异

- 回收站预览、列表和对话框的长文字不再让“、”“，”落在行首，旧版会。
- “已清除待办”列表改为和回收站一致：每条都在标题下面用小一号的字显示编辑时间。旧版只在重名时把时间放在标题右边。
- 从源码运行时，开机自启的勾选只保存设置，不写注册表，以免改掉已安装版本的启动项。

- emoji 由旧版的单色字形变为彩色，字宽也更大，含 emoji 的长行可能提前换行。
- 在待办上一行末尾按 Delete 合并时，旧版会多留两个空格，新版不留。
- 字体精简为经典宋体（原“Times New Roman”，改名）、微软雅黑和电脑默认；去掉单独的宋体，微软雅黑换成行高更紧凑的界面版。旧版共用同一份字体。
- 设置窗口各行高度按界面版雅黑统一，换字体时排版基本不变；窗口高度跟随内容，底部多留 16px（随系统缩放）。
- 托盘菜单由 Qt 绘制，样式与旧版的系统菜单略有不同。
- 托盘菜单的“新建便签”放在鼠标所在屏幕的正中（旧版放在鼠标处，会贴着任务栏）；快捷键新建仍落在光标处。

## 未移植

单实例（macOS 由系统保证）。旧版 `return_archive` 没有界面入口，未移植。启动时快捷键被占用，新旧两版都不提示。

## 旧测试基线

在 969c638 上运行 `python -m unittest discover -s tests`：419 项，19 处失败或报错，2 项跳过。涉及以下 11 个测试：

- test_note_editing：
  - test_checkbox_does_not_move_as_its_line_is_clipped_at_bottom
  - test_completed_wrapped_todo_strikes_every_display_line
  - test_footer_labels_center_in_their_own_side_regions_at_different_widths
  - test_removing_rows_at_scrolled_bottom_moves_rows_above_down_smoothly
  - test_removing_rows_collapses_from_old_position_and_respects_system_motion
  - test_selecting_empty_rows_paints_a_marker_on_each_selected_row
  - test_strike_has_no_padding_offset_and_crosses_text
  - test_visible_caret_uses_two_pixel_columns_across_note_body
  - test_welcome_guide_only_appears_on_first_launch
  - test_width_resize_reflows_todos_and_preserves_toolbar_and_title_editor
- test_side_dock：test_blank_bookmark_name_does_not_change_new_note_title
