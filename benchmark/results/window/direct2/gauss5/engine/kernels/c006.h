#pragma once
inline int candidate(const int *p, int t) {
    int v_edge4 = (((((((p[1] + p[3]) + p[5]) + p[9]) + p[15]) + p[19]) + p[21]) + p[23]);
    int v_cross6 = (((p[2] + p[10]) + p[14]) + p[22]);
    int v_diag16 = (((p[6] + p[8]) + p[16]) + p[18]);
    int v_cross24 = (((p[7] + p[11]) + p[13]) + p[17]);
    int v_center = p[12];
    int v_c = (v_cross6 + (v_cross24 << 2));
    int v_group = (((v_edge4 + (v_diag16 << 2)) + v_center) + v_c);
    int v_high = (v_group + (v_center << 3));
    int v_low = ((((v_diag16 + v_cross6) + 256) >> 2) + v_c);
    return (((v_high << 1) + v_low) >> 7);
}
