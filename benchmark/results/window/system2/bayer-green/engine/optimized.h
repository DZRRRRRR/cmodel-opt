#pragma once
inline int reference(const int *p, int t) {
    {
        int v_gh = (p[11] - p[13]);
        int v_gv = (p[7] - p[17]);
        int v_ch = (((2 * p[12]) - p[10]) - p[14]);
        int v_cv = (((2 * p[12]) - p[2]) - p[22]);
        int v_sg = (v_gh >> 31);
        int v_sc = (v_ch >> 31);
        int v_tg = (v_gv >> 31);
        int v_tc = (v_cv >> 31);
        int v_dh = (((v_gh ^ v_sg) + (v_ch ^ v_sc)) - (v_sg + v_sc));
        int v_dv = (((v_gv ^ v_tg) + (v_cv ^ v_tc)) - (v_tg + v_tc));
        int v_h = ((2 * (p[11] + p[13])) + v_ch);
        int v_v = ((2 * (p[7] + p[17])) + v_cv);
        int v_a = ((v_dh <= v_dv) ? v_h : v_v);
        int v_b = ((v_dv <= v_dh) ? v_v : v_h);
        int v_g = ((v_a + v_b) >> 3);
        return ((v_g < 0) ? 0 : ((v_g > 1023) ? 1023 : v_g));
    }
}
