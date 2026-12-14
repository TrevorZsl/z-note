"""便签行的纯数据操作，不依赖界面，两端共用。

位置是 (行, 列)，都从 0 起，列按 Python 字符计；勾选框不占列。选区是 (first, last)。
last 允许是 (len(lines), 0)，表示连最后一行的换行一起选中：空行要连换行选中才算选中。
"""


def blank(kind="text"):
    return {"type": kind, "text": "", "checked": False}


def snapshot(lines):
    return [dict(line) for line in lines]


def _reaches_note_end(lines, first, last):
    """选区从首行开头一直选到文末（如全选），最后一行是空行时也算选中。"""
    return first == (0, 0) and last == (len(lines) - 1, len(lines[-1]["text"]))


def key_selection(lines, first, last):
    """键盘选区的下端停在空待办上就算选中它；空文字行仍要选到换行。"""
    row, col = last
    if row > first[0] and row < len(lines) and lines[row]["type"] == "todo" and not lines[row]["text"]:
        return first, (row + 1, 0)
    return first, last


def drag_selection(lines, first, last):
    """鼠标拖选的下端停在空行时，连同它的换行一起选上，不会多选下一行。"""
    row, col = last
    if row > first[0] and row < len(lines) and not lines[row]["text"]:
        return first, (row + 1, 0)
    return first, last


def trimmed_range(lines, first, last):
    """选区收到高亮内容后的 (first, last)；没有可删的内容时返回 None。"""
    (first_row, first_col), (last_row, last_col) = first, last
    if last_row > first_row and last_col == 0:
        empty = last_row < len(lines) and not lines[last_row]["text"]
        if not (empty and _reaches_note_end(lines, first, last)):
            last_row -= 1
            last_col = len(lines[last_row]["text"])
    if first_row < last_row and first_col and first_col == len(lines[first_row]["text"]):
        first_row, first_col = first_row + 1, 0  # 起点在有字行的行尾：这行没有被高亮
    first, last = (first_row, first_col), (last_row, last_col)
    if first < last:
        return first, last
    # 只选中一个空行（起点在上一行行尾）时没有可删的文字，与旧版一致。
    return None


def whole_rows(lines, selection):
    """高亮覆盖两行以上的完整内容时返回 (top, bottom)，否则返回 None。"""
    span = selection and trimmed_range(lines, *selection)
    if not span:
        return None
    (top, first_col), (bottom, last_col) = span
    if bottom > top and first_col == 0 and last_col == len(lines[bottom]["text"]):
        return top, bottom
    return None


def highlights(lines, selection):
    """每行要画的高亮：(行, 起列, 止列)；空行标记的止列为 None。"""
    if not selection:
        return []
    first, last = selection
    result = []
    for row in range(first[0], min(last[0], len(lines) - 1) + 1):
        text = lines[row]["text"]
        start = first[1] if row == first[0] else 0
        end = last[1] if row == last[0] else len(text)
        if start < end:
            result.append((row, start, end))
        elif not text and (row < last[0] or (row > first[0] and _reaches_note_end(lines, first, last))):
            result.append((row, 0, None))
    return result


def _uncheck_emptied(before, line):
    # 已完成待办的文字被删空后恢复为未完成。
    if line["type"] == "todo" and line["checked"] and before and not line["text"]:
        line["checked"] = False


def _join(head, tail, text):
    line = dict(head, text=text)
    if tail.get("mergedColumn") == 1:
        line["mergedColumn"] = 1
    _uncheck_emptied(head["text"], line)
    return line


def delete_range(lines, first, last):
    """删除一段文字：首行保留行类型，尾行剩下的文字接上去。返回光标。"""
    (top, start), (bottom, end) = first, last
    head, tail = lines[top], lines[bottom]
    lines[top:bottom + 1] = [_join(head, tail, head["text"][:start] + tail["text"][end:])]
    return top, start


def insert_text(lines, position, text):
    """插入纯文本；换行后的内容成为文字行。返回光标。"""
    row, col = position
    line = lines[row]
    parts = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    left, right = line["text"][:col], line["text"][col:]
    if len(parts) == 1:
        line["text"] = left + text + right
        return row, col + len(text)
    merged = {"mergedColumn": 1} if line.get("mergedColumn") == 1 else {}
    line["text"] = left + parts[0]
    _uncheck_emptied(left + right, line)
    added = [dict(blank(), text=part, **merged) for part in parts[1:]]
    added[-1]["text"] += right
    lines[row + 1:row + 1] = added
    return row + len(added), len(parts[-1])


def enter(lines, position):
    row, col = position
    line = lines[row]
    if line["type"] == "todo" and line["text"] and col == 0:
        lines.insert(row, dict(line, text="", checked=False))
    else:
        text = line["text"]
        line["text"] = text[:col]
        lines.insert(row + 1, dict(line, text=text[col:], checked=False))
    return row + 1, 0


def backspace_at_start(lines, row):
    """光标在行首时退格。返回 (光标, 收起动画 (top, bottom, survivors) 或 None)。"""
    line = lines[row]
    if row == 0:
        if not line["text"] and len(lines) > 1:
            del lines[0]
            return (0, 0), (0, 0, 0)
        if line["type"] == "todo":
            convert_rows(lines, [0], "text")
        return (0, 0), None
    previous = lines[row - 1]
    caret = row - 1, len(previous["text"])
    if previous["type"] == line["type"] == "todo" and not previous["text"] and line["text"]:
        motion = row - 1, row - 1, 0  # 空的上一行收起，当前行滑上去
        lines[row - 1] = line
    else:
        motion = row - 1, row, 1  # 当前行并入上一行
        previous["text"] += line["text"]
    del lines[row]
    return caret, motion


def delete_line(lines, row):
    if len(lines) <= 1:
        lines[:] = [blank()]
        return (0, 0), None
    del lines[row]
    return (min(row, len(lines) - 1), 0), (row, row, 0)


def delete_rows(lines, top, bottom):
    """整行删除；整篇删光时留一行，含有待办时留空待办。"""
    removed = lines[top:bottom + 1]
    keep = []
    if len(removed) == len(lines):
        todo = any(line["type"] == "todo" for line in removed)
        keep = [dict(removed[0], type="todo" if todo else "text", text="", checked=False)]
    lines[top:bottom + 1] = keep
    motion = top, bottom, len(keep)
    if not keep and top > 0:
        return (top - 1, len(lines[top - 1]["text"])), motion
    return (min(top, len(lines) - 1), 0), motion


def insert_line(lines, row):
    lines.insert(row + 1, dict(lines[row], type="text", text="", checked=False))
    return row + 1, 0


def add_todo(lines, row):
    lines.insert(row + 1, dict(lines[row], type="todo", text="", checked=False))
    return row + 1, 0


def move_row(lines, source, target, caret):
    lines.insert(target, lines.pop(source))
    order = list(range(len(lines)))
    order.insert(target, order.pop(source))
    return order.index(caret[0]), caret[1]


def conversion_rows(caret, selection):
    if not selection:
        return [caret[0]]
    (first, _), (last, col) = selection
    if col == 0 and last > first:
        last -= 1
    return list(range(first, last + 1))


def conversion_target(lines, rows):
    todos = sum(lines[row]["type"] == "todo" for row in rows)
    return "text" if todos * 2 > len(rows) else "todo"


def convert_rows(lines, rows, kind):
    for row in rows:
        line = lines[row]
        if kind == "text" or line["type"] != "todo":
            line["checked"] = False
        line["type"] = kind


def copy_range(lines, first, last):
    """返回 (纯文本, 结构化行)；待办整条选中才保留待办结构。"""
    copied = []
    for row in range(first[0], last[0] + 1):
        line = lines[row]
        start = first[1] if row == first[0] else 0
        end = last[1] if row == last[0] else len(line["text"])
        todo = line["type"] == "todo" and start == 0 and end == len(line["text"])
        copied.append({"type": "todo" if todo else "text", "text": line["text"][start:end],
                       "checked": todo and line["checked"]})
    return "\n".join(line["text"] for line in copied), copied


def paste_lines(lines, first, last, incoming):
    """把结构化行粘贴到选区（无选区时 first == last）。返回光标。"""
    incoming = snapshot(incoming)
    (start_row, start_col), (end_row, end_col) = first, last
    head, tail = lines[start_row], lines[end_row]
    if head.get("mergedColumn") == 1:
        for line in incoming:
            line["mergedColumn"] = 1
    left, right = head["text"][:start_col], tail["text"][end_col:]
    if incoming[0]["type"] == "text" and left:
        incoming[0] = dict(head, text=left + incoming[0]["text"])
    elif incoming[0]["type"] == "todo" and left:
        incoming.insert(0, dict(head, text=left))
    if (len(incoming) > 1 and incoming[-1]["type"] == "text" and not incoming[-1]["text"]
            and end_col == 0):
        incoming[-1] = dict(tail, text="")
    caret = start_row + len(incoming) - 1, len(incoming[-1]["text"])
    incoming[-1]["text"] += right
    lines[start_row:end_row + 1] = incoming
    return caret


def word_at(text, col, after):
    """col 处紧挨的词 (起, 止)：连续的非空白或连续的空白。空行返回 None。"""
    if not text:
        return None
    index = max(0, min(len(text) - 1, col - (0 if after else 1)))
    space = text[index].isspace()
    first, last = index, index + 1
    while first and text[first - 1].isspace() == space:
        first -= 1
    while last < len(text) and text[last].isspace() == space:
        last += 1
    return first, last


def next_word(lines, position):
    """下一个词的开头，换行当空白；没有时到文末。"""
    row, col = position
    seen_space = False
    while row < len(lines):
        text = lines[row]["text"]
        while col < len(text):
            if text[col].isspace():
                seen_space = True
            elif seen_space:
                return row, col
            col += 1
        row, col, seen_space = row + 1, 0, True
    return len(lines) - 1, len(lines[-1]["text"])


def previous_word(lines, position):
    """前一个词的开头；没有时到文首。"""
    row, col = position
    while row >= 0:
        text = lines[row]["text"]
        while col and text[col - 1].isspace():
            col -= 1
        if col:
            while col and not text[col - 1].isspace():
                col -= 1
            return row, col
        row -= 1
        col = len(lines[row]["text"]) if row >= 0 else 0
    return 0, 0
