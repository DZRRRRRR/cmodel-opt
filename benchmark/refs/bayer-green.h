int reference(const int *p, int t) {
    int gh = p[11] - p[13];
    int gv = p[7] - p[17];
    int ch = 2 * p[12] - p[10] - p[14];
    int cv = 2 * p[12] - p[2] - p[22];
    int dh = (gh < 0 ? -gh : gh) + (ch < 0 ? -ch : ch);
    int dv = (gv < 0 ? -gv : gv) + (cv < 0 ? -cv : cv);
    int h = 2 * (p[11] + p[13]) + ch;
    int v = 2 * (p[7] + p[17]) + cv;
    int g = dh < dv ? ((h + 2) >> 2) : (dv < dh ? ((v + 2) >> 2) : ((h + v + 4) >> 3));
    return g < 0 ? 0 : (g > 1023 ? 1023 : g);
}
