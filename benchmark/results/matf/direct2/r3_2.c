const int c = p[4];
const int r = p[13];
int cnum = 0;
int rnum = 0;
int local_sum = 0;
int signed_sum = 0;
for (int i=0; i<9; ++i) {
    int a = p[i];
    int b = p[9+i];
    if (i != 4) {
        int shift = i % 2;
        int dc = a-c;
        int dr = b-r;
        if (dc < 0) dc = -dc;
        if (dr < 0) dr = -dr;
        int cp = dc < 68 ? a-c+1024 : 1024;
        int rp = dr < 68 ? b-r+1024 : 1024;
        cnum += cp << shift;
        rnum += rp << shift;
    }
    int diff = a-b;
    signed_sum += diff;
    if (diff < 0) diff = -diff;
    local_sum += diff | ((diff > 3*t) << 14);
}
int cf = c + ((cnum + 8) >> 4) - 768;
int rf = r + ((rnum + 8) >> 4) - 768;
int center = c-r;
if (center < 0) center = -center;
if (signed_sum < 0) signed_sum = -signed_sum;
int motion = (2*center + ((local_sum & 16383)+signed_sum+8)/9 + 2*(local_sum >> 14) + 2) >> 2;
int confidence = 0;
if (p[18] == 0 && motion < 3*t) {
    confidence = motion <= t ? 128 : ((3*t-motion)*128 + t)/(2*t);
}
return cf + (rf << 10) + (confidence << 20);
