#pragma once
inline int candidate(const int *p, int t) {
    {
        int v_gh = (p[11] - p[13]);
        int v_gv = (p[7] - p[17]);
        int v_sh = (p[10] + p[14]);
        int v_sv = (p[2] + p[22]);
        int v_center = (p[12] << 1);
        int v_ch = (v_center - v_sh);
        int v_cv = (v_center - v_sv);
        int v_shg = (v_gh >> 31);
        int v_svg = (v_gv >> 31);
        int v_shc = (v_ch >> 31);
        int v_svc = (v_cv >> 31);
        int v_dh = (((v_gh ^ v_shg) + (v_ch ^ v_shc)) - (v_shg + v_shc));
        int v_dv = (((v_gv ^ v_svg) + (v_cv ^ v_svc)) - (v_svg + v_svc));
        int v_h = (((p[11] + p[13]) << 1) + v_ch);
        int v_v = (((p[7] + p[17]) << 1) + v_cv);
        int v_a = ((v_dh <= v_dv) ? v_h : v_v);
        int v_z = ((v_dh < v_dv) ? v_h : v_v);
        int v_g = (((v_a + v_z) + 4) >> 3);
        return ((v_g < 0) ? 0 : ((v_g > 1023) ? 1023 : v_g));
    }
}
