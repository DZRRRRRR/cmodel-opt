#pragma once
inline int candidate(const int *p, int t) {
    int v_x00 = p[0];
    int v_x01 = p[1];
    int v_x02 = p[2];
    int v_l0 = ((v_x00 < v_x01) ? v_x00 : v_x01);
    int v_h0 = ((v_l0 ^ v_x00) ^ v_x01);
    int v_a0 = ((v_l0 < v_x02) ? v_l0 : v_x02);
    int v_c0 = ((v_h0 < v_x02) ? v_x02 : v_h0);
    int v_b0 = ((((v_a0 ^ v_c0) ^ v_x00) ^ v_x01) ^ v_x02);
    int v_x10 = p[3];
    int v_x11 = p[4];
    int v_x12 = p[5];
    int v_l1 = ((v_x10 < v_x11) ? v_x10 : v_x11);
    int v_h1 = ((v_l1 ^ v_x10) ^ v_x11);
    int v_a1 = ((v_l1 < v_x12) ? v_l1 : v_x12);
    int v_c1 = ((v_h1 < v_x12) ? v_x12 : v_h1);
    int v_b1 = ((((v_a1 ^ v_c1) ^ v_x10) ^ v_x11) ^ v_x12);
    int v_x20 = p[6];
    int v_x21 = p[7];
    int v_x22 = p[8];
    int v_l2 = ((v_x20 < v_x21) ? v_x20 : v_x21);
    int v_h2 = ((v_l2 ^ v_x20) ^ v_x21);
    int v_a2 = ((v_l2 < v_x22) ? v_l2 : v_x22);
    int v_c2 = ((v_h2 < v_x22) ? v_x22 : v_h2);
    int v_b2 = ((((v_a2 ^ v_c2) ^ v_x20) ^ v_x21) ^ v_x22);
    int v_a01 = ((v_a0 > v_a1) ? v_a0 : v_a1);
    int v_a = ((v_a01 > v_a2) ? v_a01 : v_a2);
    int v_c01 = ((v_c0 < v_c1) ? v_c0 : v_c1);
    int v_c = ((v_c01 < v_c2) ? v_c01 : v_c2);
    int v_b01 = ((v_b0 < v_b1) ? v_b0 : v_b1);
    int v_bh = ((v_b01 ^ v_b0) ^ v_b1);
    int v_b = ((v_b01 > v_b2) ? v_b01 : ((v_b2 < v_bh) ? v_b2 : v_bh));
    int v_al = ((v_a < v_c) ? v_a : v_c);
    int v_ah = ((v_al ^ v_a) ^ v_c);
    return ((v_b < v_al) ? v_al : ((v_b < v_ah) ? v_b : v_ah));
}
