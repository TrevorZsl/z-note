# 新旧对照

## 阶段 1 已对齐

- 字体、行高、换行位置、勾选框、删除线、工具栏和底栏坐标。200% 缩放下抽查 40 行混排文本、30 个窗口宽度：不含 emoji 的行换行全部一致，行高误差为 0。
- 删除收起、滚轮、拖动排序、圆角选区、边缘渐隐、整份快照撤销、输入法组词与取消。
- 八方向拉伸沿用 `ResizeSurface`。五个方向连续拉伸时逐帧抓屏，对侧边和内容偏移为 0。

## 已知差异

- emoji 由旧版的单色字形变为彩色，字宽也更大，含 emoji 的长行可能提前换行。
- 在待办上一行末尾按 Delete 合并时，旧版会多留两个空格，新版不留。

## 未移植

标题编辑、双栏、右键菜单、置顶置底、新建与删除便签、清除已完成、提示文字、托盘、快捷键、收纳栏、设置、回收站、更新和 macOS。旧测试的逐条对照随对应阶段补齐。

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
