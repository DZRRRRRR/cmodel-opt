#pragma once
inline int reference(const int *p, int t) {
    int v_corners = ((p[0] + p[24]) << 1);
    int v_rim = (((((((p[1] + p[3]) + p[5]) + p[9]) + p[15]) + p[19]) + p[21]) + p[23]);
    int v_tips = (((p[2] + p[10]) + p[14]) + p[22]);
    int v_diags = (((p[6] + p[8]) + p[16]) + p[18]);
    int v_cross = (((p[7] + p[11]) + p[13]) + p[17]);
    int v_s = (((v_tips + (v_cross << 2)) + (p[12] << 3)) - (p[12] << 1));
    return (((((v_corners + (v_rim << 2)) + (v_diags << 4)) + (v_s << 3)) - (v_s << 1)) >> 8);
}
