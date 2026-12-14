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
| `bottom_*` | 人工检查：Win+D 前后与旧版并行对照；多张置底、最小化全部、资源管理器重启未查 |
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
| 设置窗口与回收站还原相关 | 随阶段 4 |

## 已知差异

- emoji 由旧版的单色字形变为彩色，字宽也更大，含 emoji 的长行可能提前换行。
- 在待办上一行末尾按 Delete 合并时，旧版会多留两个空格，新版不留。
- 托盘菜单由 Qt 绘制，样式与旧版的系统菜单略有不同。

## 未移植

设置、回收站、更新、开机启动、单实例和 macOS。启动时快捷键被占用，新旧两版都不提示。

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
