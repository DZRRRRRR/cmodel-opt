// Original 10-bit center-pixel operation, row-major 5x5 patch.
// t is the RMS threshold. Rounding and the inclusive comparison are intentional.
inline int reference(const int *p, int t) {
    int sum = 0, squares = 0, inner = 0;
    for (int i = 0; i < 25; ++i) {
        sum += p[i];
        squares += p[i] * p[i];
        if (i / 5 >= 1 && i / 5 <= 3 && i % 5 >= 1 && i % 5 <= 3)
            inner += p[i];
    }
    return 25 * squares - sum * sum <= 625 * t * t ? (inner + 4) / 9 : p[12];
}
