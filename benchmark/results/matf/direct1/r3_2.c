const int c = p[4];
const int r = p[13];
int cpack = (c + 65536) << 3;
int rpack = (r + 65536) << 3;
const int center_delta = c - r;
const int center = center_delta < 0 ? -center_delta : center_delta;
int local_sum = center;
int local_hits = center > 3*t;
int signed_sum = center_delta;
for (int i=0; i<9; ++i) {
    if (i != 4) {
        int a = p[i];
        int b = p[9+i];
        int spatial = i % 2;
        int dc = a-c;
        int dr = b-r;
        int ca = dc < 0 ? -dc : dc;
        int ra = dr < 0 ? -dr : dr;
        int cp = a + 65536;
        int rp = b + 65536;
        int cv = ca < 40 ? cp << 1 : ca < 74 ? cp : 0;
        int rv = ra < 40 ? rp << 1 : ra < 74 ? rp : 0;
        cpack += cv << spatial;
        rpack += rv << spatial;
        int diff = a-b;
        signed_sum += diff;
        diff = diff < 0 ? -diff : diff;
        local_sum += diff;
        local_hits += diff > 3*t;
    }
}
int cnum = cpack & 65535;
int rnum = rpack & 65535;
int cden = cpack >> 16;
int rden = rpack >> 16;
int cf = (cnum + (cden >> 1)) / cden;
int rf = (rnum + (rden >> 1)) / rden;
signed_sum = signed_sum < 0 ? -signed_sum : signed_sum;
int motion = (2*center + (local_sum+4)/9 + (signed_sum+4)/9 + 2*local_hits + 2) >> 2;
int confidence = p[18] == 0 && motion < 3*t ? (motion <= t ? 128 : ((3*t-motion)*128 + t)/(2*t)) : 0;
return cf + (rf << 10) + (confidence << 20);
