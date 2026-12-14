#pragma once
inline int candidate(const int *p, int t) {
    {
        int v_p0 = p[0];
        int v_p1 = p[1];
        int v_p2 = p[2];
        int v_p3 = p[3];
        int v_p4 = p[4];
        int v_p5 = p[5];
        int v_p6 = p[6];
        int v_p7 = p[7];
        int v_p8 = p[8];
        int v_l0 = ((v_p0 < v_p1) ? v_p0 : v_p1);
        int v_h0 = ((v_p0 ^ v_p1) ^ v_l0);
        int v_l1 = ((v_l0 < v_p2) ? v_l0 : v_p2);
        int v_h2 = ((v_h0 > v_p2) ? v_h0 : v_p2);
        int v_l2 = ((((v_p0 ^ v_p1) ^ v_p2) ^ v_l1) ^ v_h2);
        int v_l3 = ((v_p3 < v_p4) ? v_p3 : v_p4);
        int v_h3 = ((v_p3 ^ v_p4) ^ v_l3);
        int v_l4 = ((v_l3 < v_p5) ? v_l3 : v_p5);
        int v_h5 = ((v_h3 > v_p5) ? v_h3 : v_p5);
        int v_l5 = ((((v_p3 ^ v_p4) ^ v_p5) ^ v_l4) ^ v_h5);
        int v_l6 = ((v_p6 < v_p7) ? v_p6 : v_p7);
        int v_h6 = ((v_p6 ^ v_p7) ^ v_l6);
        int v_l7 = ((v_l6 < v_p8) ? v_l6 : v_p8);
        int v_h8 = ((v_h6 > v_p8) ? v_h6 : v_p8);
        int v_l8 = ((((v_p6 ^ v_p7) ^ v_p8) ^ v_l7) ^ v_h8);
        int v_x9 = ((v_l1 > v_l4) ? v_l1 : v_l4);
        int v_x10 = ((v_x9 > v_l7) ? v_x9 : v_l7);
        int v_x11 = ((v_h2 < v_h5) ? v_h2 : v_h5);
        int v_x12 = ((v_x11 < v_h8) ? v_x11 : v_h8);
        int v_l13 = ((v_l2 < v_l5) ? v_l2 : v_l5);
        int v_h13 = ((v_l2 ^ v_l5) ^ v_l13);
        int v_x14 = ((v_h13 < v_l8) ? v_h13 : v_l8);
        int v_x15 = ((v_l13 > v_x14) ? v_l13 : v_x14);
        int v_l16 = ((v_x10 < v_x12) ? v_x10 : v_x12);
        int v_h16 = ((v_x10 ^ v_x12) ^ v_l16);
        int v_x17 = ((v_h16 < v_x15) ? v_h16 : v_x15);
        int v_x18 = ((v_l16 > v_x17) ? v_l16 : v_x17);
        return v_x18;
    }
}
