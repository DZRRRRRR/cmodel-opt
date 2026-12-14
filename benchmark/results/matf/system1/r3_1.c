const int c = p[4];
const int r = p[13];
int csum = (c << 11) + 8;
int rsum = (r << 11) + 8;
int local_sum = 0;
int local_hits = 0;
int signed_sum = 0;
for (int i=0; i<9; ++i) {
    int a = p[i];
    int b = p[9+i];
    if (i != 4) {
        int da = a-c;
        int db = b-r;
        da = da < 0 ? -da : da;
        db = db < 0 ? -db : db;
        int ca = (a << 8) + 1;
        int rb = (b << 8) + 1;
        int cterm = da < 47 ? ca << 1 : (da < 78 ? ca : 0);
        int rterm = db < 47 ? rb << 1 : (db < 78 ? rb : 0);
        csum += i % 2 == 0 ? cterm : cterm + cterm;
        rsum += i % 2 == 0 ? rterm : rterm + rterm;
    }
    int diff = a-b;
    signed_sum += diff;
    diff = diff < 0 ? -diff : diff;
    local_sum += diff;
    local_hits += diff > 3*t;
}
int cden = csum & 255;
int rden = rsum & 255;
int cf = ((csum >> 8) + (cden >> 1)) / cden;
int rf = ((rsum >> 8) + (rden >> 1)) / rden;
int center = c-r;
center = center < 0 ? -center : center;
signed_sum = signed_sum < 0 ? -signed_sum : signed_sum;
int motion = (2*center + (local_sum+4)/9 + (signed_sum+4)/9 + 2*local_hits + 2) >> 2;
int confidence = 0;
if (p[18] == 0 && motion < 3*t) {
    confidence = motion <= t ? 128 : ((3*t-motion)*128 + t)/(2*t);
}
return cf + (rf << 10) + (confidence << 20);
