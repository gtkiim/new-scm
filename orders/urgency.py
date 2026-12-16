"""발주 긴급도: 긴급 / 우선 / 보통.

조립가능 화면의 납기 우선순위와 같은 값·이름·색을 씁니다.
저장값 1=긴급, 2=우선, 행이 없으면 보통. CSS 클래스 키는 urgent / high / normal.
"""

URGENT, HIGH, NORMAL = 1, 2, None

# (저장값, 키, 이름) 순서대로 화면의 선택칸·범례에 씀
LEVELS = [(URGENT, "urgent", "긴급"), (HIGH, "high", "우선"), (NORMAL, "normal", "보통")]
KEY = {v: k for v, k, _ in LEVELS}
LABEL = {v: l for v, _, l in LEVELS}
BY_KEY = {k: v for v, k, _ in LEVELS}


def key(level):
    return KEY.get(level, "normal")


def label(level):
    return LABEL.get(level, "보통")
