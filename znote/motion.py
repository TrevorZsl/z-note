"""动效的时长与缓动公式，数值与 Tk 版逐项一致。"""
import math

TICK_MS = 10
WHEEL_TICK_MS = 16

NOTE_SINGLE = 0.16        # 单张便签显示、隐藏
NOTE_LOCAL = 0.15         # 全部显隐、新建、启动、设置和回收站窗口
ROW_REMOVAL = 0.15        # 删除整行收起
DOCK_HOVER = 0.10         # 书签悬停伸出
DOCK_HOVER_OPEN = 0.08    # 悬停主入口展开防抖
DOCK_HOVER_LEAVE = 0.22   # 离开保持区后自动收起延迟
DOCK_HOVER_CLICK_GUARD = 0.40  # 悬停展开后的点击保护窗口，防止顺手点击反手收起
DOCK_OPEN, DOCK_CLOSE = 0.25, 0.21
DOCK_STAGGER = 0.34       # 书签依次抽出或缩回的错峰占比上限
DOCK_SCROLL = 0.12
WHEEL_TIME_CONSTANT = .04
WHEEL_POINTS = 27         # 每格滚轮 27pt
LIFT, GLIDE = 30, 26      # 拖动行：浮起、滑动的弹簧快慢，约 0.15 秒走完九成
CARET_BACK = .12          # 拖动的行落稳多久后光标再出现


def frame_interval(rate):
    """按屏幕刷新率每次刷新走两拍（毫秒），任何屏幕都不漏帧。"""
    return max(1, int(500 / rate))


class Spring:
    """临界阻尼弹簧，不回弹。按时间求解析解，60Hz 和 144Hz 走同一条轨迹；中途改目标时速度接得上。"""
    __slots__ = "x", "v"

    def __init__(self, x=0.0, v=0.0):
        self.x, self.v = x, v

    def step(self, target, rate, dt, rest):
        """rest 是 (距离, 速度)：都低于它时停在 target。"""
        away = self.x - target
        push, left = self.v + rate * away, math.exp(-rate * dt)
        self.x = target + (away + push * dt) * left
        self.v = (push - rate * (away + push * dt)) * left
        if abs(self.x - target) < rest[0] and abs(self.v) < rest[1]:
            self.x, self.v = float(target), 0.0


def smoothstep(t):
    return t * t * (3 - 2 * t)


def ease_out(t, power):
    return 1 - (1 - t) ** power


def removal_left(t):
    """收起动画剩余的比例：先快后慢，首帧位移比三次方平缓。"""
    return (1 - t) ** 2


def wheel_step(remaining, elapsed):
    """按实际经过时间推进滚轮，电脑繁忙时下一帧会追上进度。返回本帧整数像素。"""
    progress = -math.expm1(-elapsed / WHEEL_TIME_CONSTANT)
    step = min(int(abs(remaining)), max(1, round(abs(remaining) * progress)))
    return step if remaining > 0 else -step
