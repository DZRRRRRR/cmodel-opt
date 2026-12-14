"""可复现的局部筛选示例。依赖 NumPy，不模拟面积或真实图像分布。"""

import numpy as np


def evaluate():
    # 对固定 d 和 w，a、b 同加整数 c 会使每个输出同加 c，故每个 d 只需取一组 a、b。
    d = np.arange(-4095, 4096, dtype=np.int64)[:, None]
    a = np.maximum(-d, 0)
    b = a + d
    w = np.arange(257, dtype=np.int64)[None, :]
    golden = (a * (256 - w) + b * w + 128) // 256
    exact = (a * 256 + d * w + 128) // 256
    assert np.array_equal(exact, golden)

    # t 是差值舍去的低位数，s 是权重舍去的低位数。一次只动一个，最后再测组合。
    for name, t, s in [
        ("E2", 0, 0), ("W1", 0, 1), ("D1", 1, 0),
        ("D2", 2, 0), ("D3", 3, 0), ("D1+W1", 1, 1),
    ]:
        # 有符号差值向零截断。权重四舍五入，满量程单独走旁路。
        dq = np.sign(d) * (np.abs(d) >> t)
        u = (w + (1 << s) // 2) >> s
        scale = 1 << (8 - s - t)
        bypass = u == (256 >> s)
        weight = np.where(bypass, 0, u)
        value = (a * scale + dq * weight + scale // 2) // scale
        out = np.where(bypass, b, value)
        assert np.all((np.minimum(a, b) <= out) & (out <= np.maximum(a, b)))
        assert np.array_equal(out[:, :1], a) and np.array_equal(out[:, -1:], b)
        error = np.abs(out - golden)
        i, j = np.unravel_index(error.argmax(), error.shape)
        yield (name, f"S{13-t} x U{8-s}", int(error.max()),
               tuple(map(int, (a[i, 0], b[i, 0], w[0, j], golden[i, j], out[i, j]))))


if __name__ == "__main__":
    print("每个候选枚举 8191 × 257 = 2,105,087 个 (差值, 权重) 组合")
    print("候选    主乘法输入    最大误差(LSB)   (a, b, w, 原输出, 候选输出)")
    for label, widths, worst, example in evaluate():
        print(f"{label:<8}{widths:<14}{worst:<16}{example}")
