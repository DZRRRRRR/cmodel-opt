#pragma once
inline int reference(const int *p, int t) {
    {
        int v_x0 = p[0];
        int v_x1 = p[1];
        int v_x2 = p[2];
        int v_x3 = p[3];
        int v_x4 = p[4];
        int v_x5 = p[5];
        int v_x6 = p[6];
        int v_x7 = p[7];
        int v_x8 = p[8];
        if (((v_x1 >> 1) > (v_x2 >> 1))) {
            int v_q0 = v_x1;
            v_x1 = v_x2;
            v_x2 = v_q0;
        }
        if (((v_x4 >> 1) > (v_x5 >> 1))) {
            int v_q1 = v_x4;
            v_x4 = v_x5;
            v_x5 = v_q1;
        }
        if (((v_x7 >> 1) > (v_x8 >> 1))) {
            int v_q2 = v_x7;
            v_x7 = v_x8;
            v_x8 = v_q2;
        }
        if (((v_x0 >> 1) > (v_x1 >> 1))) {
            int v_q3 = v_x0;
            v_x0 = v_x1;
            v_x1 = v_q3;
        }
        if (((v_x3 >> 1) > (v_x4 >> 1))) {
            int v_q4 = v_x3;
            v_x3 = v_x4;
            v_x4 = v_q4;
        }
        if (((v_x6 >> 1) > (v_x7 >> 1))) {
            int v_q5 = v_x6;
            v_x6 = v_x7;
            v_x7 = v_q5;
        }
        if (((v_x1 >> 1) > (v_x2 >> 1))) {
            int v_q6 = v_x1;
            v_x1 = v_x2;
            v_x2 = v_q6;
        }
        if (((v_x4 >> 1) > (v_x5 >> 1))) {
            int v_q7 = v_x4;
            v_x4 = v_x5;
            v_x5 = v_q7;
        }
        if (((v_x7 >> 1) > (v_x8 >> 1))) {
            int v_q8 = v_x7;
            v_x7 = v_x8;
            v_x8 = v_q8;
        }
        v_x3 = ((v_x0 > v_x3) ? v_x0 : v_x3);
        v_x5 = ((v_x5 > v_x8) ? v_x8 : v_x5);
        if (((v_x4 >> 1) > (v_x7 >> 1))) {
            int v_q11 = v_x4;
            v_x4 = v_x7;
            v_x7 = v_q11;
        }
        v_x6 = ((v_x3 > v_x6) ? v_x3 : v_x6);
        v_x4 = ((v_x1 > v_x4) ? v_x1 : v_x4);
        v_x2 = ((v_x2 > v_x5) ? v_x5 : v_x2);
        v_x4 = ((v_x4 > v_x7) ? v_x7 : v_x4);
        if (((v_x4 >> 1) > (v_x2 >> 1))) {
            int v_q16 = v_x4;
            v_x4 = v_x2;
            v_x2 = v_q16;
        }
        v_x4 = ((v_x6 > v_x4) ? v_x6 : v_x4);
        v_x4 = ((v_x4 > v_x2) ? v_x2 : v_x4);
        return v_x4;
    }
}
