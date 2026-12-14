#pragma once
inline int reference(const int *p, int t) {
    int v_center = (p[12] << 1);
    int v_nearH = (p[11] + p[13]);
    int v_nearV = (p[7] + p[17]);
    int v_maxH = ((p[11] < p[13]) ? p[13] : p[11]);
    int v_maxV = ((p[7] < p[17]) ? p[17] : p[7]);
    int v_gh = ((v_maxH << 1) - v_nearH);
    int v_gv = ((v_maxV << 1) - v_nearV);
    int v_farH = (p[10] + p[14]);
    int v_farV = (p[2] + p[22]);
    int v_ch = (v_center - v_farH);
    int v_cv = (v_center - v_farV);
    int v_dh = (v_gh + ((v_ch ^ (v_ch >> 31)) - (v_ch >> 31)));
    int v_dv = (v_gv + ((v_cv ^ (v_cv >> 31)) - (v_cv >> 31)));
    int v_h = ((v_nearH << 1) + v_ch);
    int v_v = ((v_nearV << 1) + v_cv);
    int v_r = ((v_dh < v_dv) ? v_h : v_v);
    int v_chosen = ((v_dh == v_dv) ? ((v_h + v_v) >> 1) : v_r);
    int v_g = ((v_chosen + 2) >> 2);
    return ((v_g < 0) ? 0 : ((v_g > 1023) ? 1023 : v_g));
}
