#pragma once
inline int reference(const int *p, int t) {
    int v_gh = (p[11] - p[13]);
    int v_gv = (p[7] - p[17]);
    int v_center = (p[12] << 1);
    int v_ch = (v_center - (p[10] + p[14]));
    int v_cv = (v_center - (p[2] + p[22]));
    int v_sh = (v_gh >> 31);
    int v_sv = (v_gv >> 31);
    int v_th = (v_ch >> 31);
    int v_tv = (v_cv >> 31);
    int v_dh = (((v_gh ^ v_sh) - v_sh) + ((v_ch ^ v_th) - v_th));
    int v_dv = (((v_gv ^ v_sv) - v_sv) + ((v_cv ^ v_tv) - v_tv));
    int v_h = (((p[11] + p[13]) << 1) + v_ch);
    int v_v = (((p[7] + p[17]) << 1) + v_cv);
    int v_chosen = ((v_dh < v_dv) ? v_h : v_v);
    int v_n = ((v_dh == v_dv) ? ((v_h + v_v) >> 1) : v_chosen);
    int v_g = (v_n >> 2);
    return ((v_g < 0) ? 0 : ((v_g > 1023) ? 1023 : v_g));
}
