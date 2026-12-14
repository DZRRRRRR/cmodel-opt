#pragma once
inline int reference(const int *p, int t) {
    {
        int v_near = (((((((p[1] + p[3]) + p[5]) + p[9]) + p[15]) + p[19]) + p[21]) + p[23]);
        int v_outer = (((p[2] + p[10]) + p[14]) + p[22]);
        int v_diag = (((p[6] + p[8]) + p[16]) + p[18]);
        int v_axis = (((p[7] + p[11]) + p[13]) + p[17]);
        int v_mid = ((p[12] + v_axis) << 2);
        int v_mix = ((v_outer + v_mid) + (p[12] << 1));
        int v_low = (((p[0] + p[24]) + 64) << 1);
        int v_upper = (((v_near + (v_diag << 2)) + v_mix) << 2);
        return (((v_low + v_upper) + (v_mix << 1)) >> 8);
    }
}
