"""便签和弹窗的淡入淡出，按实际时间推进，中途反向从当前帧开始。"""
from dataclasses import dataclass
import time

from PySide6.QtCore import QObject, Qt, QTimer

from . import motion, platform


@dataclass
class _Transition:
    origin: tuple       # 便签保存的位置
    visible: bool
    start: tuple        # (x, y, 不透明度)
    target: tuple
    current: tuple
    began: float
    duration: float


class NoteMotion(QObject):
    """所有便签共用一个计时器；动画只改窗口位置和透明度，不改保存的位置。"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._active = {}
        self._timer = QTimer(self, interval=motion.TICK_MS, timerType=Qt.TimerType.PreciseTimer,
                             timeout=self._tick)

    def rect(self, note):
        """便签保存位置上的矩形，不受进行中的动画影响。"""
        rect = note.geometry()
        if note in self._active:
            rect.moveTo(*self._active[note].origin)
        return rect

    @staticmethod
    def _apply(note, transition, frame):
        note.setWindowOpacity(frame[2])
        if frame[:2] != transition.current[:2]:
            note.move(*frame[:2])
        transition.current = frame

    def change(self, note, visible, *, duration, offset=(0, 0), temporary_raise=False, first_show=False,
               show_window=True, activate=False):
        """show_window=False：窗口已经显示，只淡入透明度（启动时使用）。"""
        def apply_now():
            if visible:
                if first_show:
                    note.setWindowOpacity(note.note["opacity"])
                if show_window:
                    note.reveal(temporary_raise=temporary_raise)
                if activate:
                    platform.activate(note)
            else:
                note.conceal()

        if not platform.animations_enabled() or note.grabbed or note.composing:
            apply_now()
            return None
        previous = self._active.get(note)
        if not first_show and note.note.get("visible", True) == visible:
            if visible and previous is None:
                apply_now()  # 已显示的便签仍然前移
            elif visible and activate:
                platform.activate(note)
            return None
        x, y = previous.origin if previous else (note.x(), note.y())
        away = x + offset[0], y + offset[1], 0
        opacity = note.note["opacity"]
        current = previous.current if previous else (x, y, 0 if visible else opacity)
        start = away if visible and previous is None else current
        transition = _Transition((x, y), visible, start, (x, y, opacity) if visible else away, current,
                                 0.0, duration)
        # 显示本身会结束旧动画，反向时先取出旧状态。
        self._active.pop(note, None)
        if visible:
            note.setWindowOpacity(start[2])
            if show_window:
                note.reveal(temporary_raise=temporary_raise)
            self._active[note] = transition
            self._apply(note, transition, start)
            if activate:
                platform.activate(note)
            note.repaint()
        else:
            note.cancel_dock_reveal()
            note.note["visible"] = False
            self._active[note] = transition
            self._apply(note, transition, start)
        # 等显示、激活和首次绘制都完成后再开始计时，避免吃掉首帧动画时长。
        transition.began = time.perf_counter()
        self._timer.start()
        return transition

    def change_all(self, notes, visible, *, offset_for=None, **options):
        started = [self.change(note, visible, duration=motion.NOTE_LOCAL,
                               offset=offset_for(note) if offset_for else (0, 0), **options)
                   for note in notes]
        # 等这一批窗口都准备好，再统一开始计时。
        began = time.perf_counter()
        for transition in filter(None, started):
            transition.began = began

    def _tick(self):
        now = time.perf_counter()
        for note, transition in list(self._active.items()):
            elapsed = (now - transition.began) / transition.duration
            if elapsed >= 1:
                self.finish(note)
                continue
            progress = motion.smoothstep(elapsed)
            x, y, opacity = (a + (b - a) * progress for a, b in zip(transition.start, transition.target))
            self._apply(note, transition, (round(x), round(y), opacity))

    def finish(self, note, *, apply_target=True):
        """立即结束动画，返回便签原来的位置；没有动画时返回 None。"""
        transition = self._active.pop(note, None)
        if transition is None:
            return None
        if not self._active:
            self._timer.stop()
        hiding = apply_target and not transition.visible
        if hiding:
            note.setWindowOpacity(0)
        if transition.current[:2] != transition.origin:
            note.move(*transition.origin)
        if hiding:
            note.conceal()
        note.setWindowOpacity(note.note["opacity"])
        return transition.origin

    def finish_all(self):
        for note in tuple(self._active):
            self.finish(note)


def fade(window, target, done=lambda: None):
    """弹窗淡入或淡出，结束后执行 done；再次调用会从当前透明度反向。"""
    timer = getattr(window, "_fade", None)
    if timer is not None:
        timer.stop()
    start, began = window.windowOpacity(), time.perf_counter()
    if not platform.animations_enabled() or start == target:
        window.setWindowOpacity(target)
        done()
        return

    def frame():
        progress = min(1, (time.perf_counter() - began) / motion.NOTE_LOCAL)
        window.setWindowOpacity(start + (target - start) * motion.smoothstep(progress))
        if progress == 1:
            window._fade.stop()
            done()

    window._fade = QTimer(window, interval=motion.TICK_MS, timerType=Qt.TimerType.PreciseTimer, timeout=frame)
    window._fade.start()
