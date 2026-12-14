int reference(const int *p, int t) {
    int sum = 0;
    for (int y = 0; y < 5; ++y) {
        int row = 5 * y;
        int horizontal = p[row] + 4 * p[row + 1] + 6 * p[row + 2]
                         + 4 * p[row + 3] + p[row + 4];
        int weight = y == 2 ? 6 : ((y == 1 || y == 3) ? 4 : 1);
        sum += weight * horizontal;
    }
    return (sum + 128) >> 8;
}
