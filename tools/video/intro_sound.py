"""랜딩페이지 소개 영상(intro.mp4)의 소리를 만든다.

녹음한 음원이나 남의 음악을 쓰지 않고 numpy 로 한 소리씩 합성한다. 저작권 걱정이 없고,
장면이 바뀌면 박자표(intro_cues.js)만 고쳐 다시 돌리면 소리도 같이 옮겨 간다.

    python3 tools/video/intro_sound.py 결과.wav

차분하게 (2026-12 다시 씀): 북이나 크게 치는 소리 없이, 장면마다 바뀌는 부드러운 화음과
그 위에 천천히 흐르는 종소리 아르페지오, 낮게 받치는 베이스만 쓴다. 화면의 클릭과 줄 나타남에는
작고 둥근 소리를 붙이고, 신통픽이 처음 나올 때와 끝에만 맑은 종을 한 번 울린다.
"""

import json
import os
import sys
import wave

import numpy as np

SR = 44100
HERE = os.path.dirname(os.path.abspath(__file__))
RNG = np.random.default_rng(7)
BEAT = 60 / 76            # 76 BPM. 아르페지오는 8분음표


def load_cues():
    with open(os.path.join(HERE, 'intro_cues.js'), encoding='utf-8') as source:
        text = source.read()
    body = text[text.index('INTRO_CUES'):]
    return json.loads(body[body.index('{'):body.rindex('}') + 1])


def secs(n):
    return np.arange(int(n * SR)) / SR


def lowpass_fft(x, cutoff, order=2):
    """주파수 영역에서 깎는 저역 통과 (파이썬 반복문 없이)."""
    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(len(x), 1 / SR)
    spec *= 1 / (1 + (freqs / cutoff) ** (2 * order)) ** .5
    return np.fft.irfft(spec, len(x))


def highpass_fft(x, cutoff, order=2):
    spec = np.fft.rfft(x)
    freqs = np.fft.rfftfreq(len(x), 1 / SR)
    ratio = (freqs / cutoff) ** (2 * order)
    spec *= (ratio / (1 + ratio)) ** .5
    return np.fft.irfft(spec, len(x))


class Mix:
    def __init__(self, seconds):
        self.n = int(seconds * SR)
        self.dry = np.zeros((2, self.n))
        self.send = np.zeros((2, self.n))   # 울림(리버브)으로 보내는 몫

    def add(self, at, sig, gain=1.0, pan=0.0, verb=0.0):
        start = int(at * SR)
        if start >= self.n or len(sig) == 0:
            return
        sig = sig[:self.n - start] * gain
        left, right = np.cos((pan + 1) * np.pi / 4), np.sin((pan + 1) * np.pi / 4)
        for ch, g in ((0, left), (1, right)):
            self.dry[ch, start:start + len(sig)] += sig * g * 1.41
            if verb:
                self.send[ch, start:start + len(sig)] += sig * g * 1.41 * verb

    def render(self):
        ir_len = int(3.2 * SR)
        t = np.arange(ir_len) / SR
        out = self.dry.copy()
        for ch in range(2):
            ir = RNG.standard_normal(ir_len) * np.exp(-t * 1.9)
            ir = lowpass_fft(ir, 4200)
            ir[:int(.02 * SR)] = 0
            ir /= np.sqrt(np.sum(ir ** 2))
            size = 1 << int(np.ceil(np.log2(self.n + ir_len)))
            wet = np.fft.irfft(np.fft.rfft(self.send[ch], size) * np.fft.rfft(ir, size), size)[:self.n]
            out[ch] += wet * .6
        return out


# ── 악기 ─────────────────────────────────────────
def soft_click():
    """마우스 딸깍을 작고 둥글게."""
    t = secs(.06)
    tick = highpass_fft(RNG.standard_normal(len(t)), 2200) * np.exp(-t * 320) * .5
    body = np.sin(2 * np.pi * 900 * t) * np.exp(-t * 90) * .4
    return tick + body


def drop(freq):
    """물방울처럼 둥근 짧은 소리 (줄이 나타날 때)."""
    t = secs(.22)
    f = freq * (1 + .25 * np.exp(-t * 40))
    return np.sin(2 * np.pi * np.cumsum(f) / SR) * np.exp(-t * 18) * np.minimum(1, t / .004)


def bell(freq, length=1.8):
    t = secs(length)
    tone = (np.sin(2 * np.pi * freq * t) + .35 * np.sin(2 * np.pi * freq * 2.0 * t) * np.exp(-t * 3)
            + .12 * np.sin(2 * np.pi * freq * 3.01 * t) * np.exp(-t * 6))
    return tone * np.exp(-t * 2.2) * np.minimum(1, t / .006)


def keys(freq, length):
    """부드러운 전자 피아노 비슷한 소리 (아르페지오)."""
    t = secs(length)
    tone = np.sin(2 * np.pi * freq * t + .6 * np.sin(2 * np.pi * freq * 2 * t) * np.exp(-t * 5))
    return tone * np.exp(-t * 2.8) * np.minimum(1, t / .01)


def pad(freqs, length):
    """느리게 차오르고 빠지는 화음. 사인 둘을 살짝 어긋나게 겹쳐 부드럽게 흔들린다."""
    t = secs(length)
    sig = np.zeros(len(t))
    for f in freqs:
        for d in (-.0025, .0025):
            sig += np.sin(2 * np.pi * f * (1 + d) * t) * .16
            sig += np.sin(2 * np.pi * f * 2 * (1 + d) * t) * .03
    env = np.minimum(1, t / 1.2) * np.minimum(1, np.maximum(0, length - t) / 1.0)
    return sig * env


def sub(freq, length):
    t = secs(length)
    env = np.minimum(1, t / .6) * np.minimum(1, np.maximum(0, length - t) / .8)
    return np.sin(2 * np.pi * freq * t) * env


# ── 곡 ──────────────────────────────────────────
# 장면마다 한 화음: Cmaj7, Am7, Fmaj7, G6, Em7, Fmaj7, Cmaj7/E, Dm7, Cadd9
CHORDS = [
    (65.41, [261.63, 329.63, 392.00, 493.88]),
    (55.00, [220.00, 261.63, 329.63, 392.00]),
    (43.65, [220.00, 261.63, 349.23, 329.63]),
    (49.00, [196.00, 246.94, 293.66, 329.63]),
    (41.20, [246.94, 293.66, 329.63, 392.00]),
    (43.65, [220.00, 261.63, 349.23, 440.00]),
    (41.20, [261.63, 329.63, 392.00, 493.88]),
    (36.71, [220.00, 261.63, 293.66, 349.23]),
    (65.41, [261.63, 293.66, 329.63, 392.00]),
]


def build(cues):
    total = cues['total']
    mix = Mix(total + .05)
    marks = cues['chords'] + [total]

    for k in range(len(cues['chords'])):
        a, b = marks[k], marks[k + 1]
        root, notes = CHORDS[k % len(CHORDS)]
        length = b - a + 1.2
        mix.add(a, pad(notes, length), .32, verb=.55)
        if k > 0:                                   # 첫 장면은 화음만으로 조용히 연다
            mix.add(a, sub(root * 2, length), .22)
        # 아르페지오: 화음 소리를 위아래로 천천히. 첫 장면과 원칙 장면은 띄엄띄엄
        sparse = k in (0, 7)
        step = BEAT * (1 if sparse else .5)
        order = [0, 1, 2, 3, 2, 1]
        at, i = a + (.6 if k == 0 else .2), 0
        while at < b - .25:
            f = notes[order[i % len(order)]] * 2
            mix.add(at, keys(f, 1.4), .085 if sparse else .07, pan=-.35 + .7 * ((i % 4) / 3), verb=.45)
            at += step
            i += 1

    # 신통픽이 처음 나올 때와 끝에 맑은 종
    for at in cues['chimes']:
        mix.add(at, bell(1046.5, 3.0) * .6 + bell(1568.0, 3.0) * .35, .22, verb=.8)

    # 점 50개가 켜질 때: 아주 작게 반짝
    d = cues['dots']
    for i in range(0, d['count'], 5):
        at = d['start'] + (d['end'] - d['start']) * i / d['count']
        mix.add(at, drop([1318.5, 1568.0, 1760.0, 1975.5, 2093.0][(i // 5) % 5]), .05, pan=-.5 + i / d['count'], verb=.4)

    # 화면 속 움직임
    pent = [783.99, 880.0, 987.77, 1174.66, 1318.5, 1568.0]
    for key in ('susinPaste', 'susinRows', 'sotongRows'):
        for i, at in enumerate(cues[key]):
            mix.add(at, drop(pent[i % len(pent)]), .07, pan=.35, verb=.3)
    for at in cues['clicks']:
        mix.add(at, soft_click(), .45, pan=.2)
    for at in cues['pops']:
        mix.add(at, drop(1046.5), .12, pan=.3, verb=.4)
    for i, at in enumerate(cues['log']):
        mix.add(at, drop(1174.66 if i < 3 else 880.0), .09, pan=.3, verb=.3)
    for i, at in enumerate(cues['report']):
        mix.add(at, drop([1046.5, 880.0, 880.0][i]), .1, pan=.25, verb=.4)
    for i, at in enumerate(cues['rules']):
        mix.add(at, bell([659.25, 783.99, 987.77][i], 1.6), .1, verb=.6)

    out = mix.render()[:, :int(total * SR)]
    # 마무리: 낮은 웅웅거림 빼고, 부드럽게 눌러 소리 크기를 맞추고, 처음과 끝을 닫는다
    out = np.stack([highpass_fft(ch, 35) for ch in out])
    out = np.tanh(out * 1.05) / np.tanh(1.05)
    out /= np.max(np.abs(out)) / .82
    fade = int(2.0 * SR)
    out[:, -fade:] *= np.linspace(1, 0, fade) ** 2
    rise = int(.6 * SR)
    out[:, :rise] *= np.linspace(0, 1, rise)
    return out


def write_wav(path, stereo):
    data = (np.clip(stereo.T, -1, 1) * 32767).astype('<i2')
    with wave.open(path, 'wb') as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(SR)
        out.writeframes(data.tobytes())


def main():
    if len(sys.argv) < 2:
        print(__doc__)
        return 1
    write_wav(sys.argv[1], build(load_cues()))
    print(sys.argv[1])
    return 0


if __name__ == '__main__':
    sys.exit(main())
