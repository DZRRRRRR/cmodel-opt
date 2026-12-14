#pragma once
inline int reference(const int *p, int t) {
    {
        int v_co = ((p[0] + p[24]) << 1);
        int v_ed = (((((((p[1] + p[3]) + p[5]) + p[9]) + p[15]) + p[19]) + p[21]) + p[23]);
        int v_ax = (((p[2] + p[10]) + p[14]) + p[22]);
        int v_dg = (((p[6] + p[8]) + p[16]) + p[18]);
        int v_cr = (((p[7] + p[11]) + p[13]) + p[17]);
        int v_u = (v_ax + (v_cr << 2));
        int v_sum = ((((((v_co + (v_ed << 2)) + (v_dg << 4)) + (v_u << 2)) + (v_u << 1)) + (p[12] << 5)) + (p[12] << 2));
        return (v_sum >> 8);
    }
}
