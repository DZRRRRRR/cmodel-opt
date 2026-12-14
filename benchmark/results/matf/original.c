// Function body for int candidate(const int *p, int t).
// p[0..8] current, p[9..17] reference, row-major 3x3; p[18] frame-cut flag.
// t is the per-level noise scale. The output packs current, reference and weight.
const int c = p[4];
const int r = p[13];
int cnum = 0;
int rnum = 0;
int cden = 0;
int rden = 0;
int local_sum = 0;
int local_hits = 0;
int signed_sum = 0;
for (int i=0; i<9; ++i) {
    int a = p[i];
    int b = p[9+i];
    int spatial = i == 4 ? 4 : (i % 2 == 0 ? 1 : 2);
    int dc = a-c;
    if (dc < 0) dc = -dc;
    int dr = b-r;
    if (dr < 0) dr = -dr;
    int cw = 64 - ((dc*dc + 64) >> 7);
    int rw = 64 - ((dr*dr + 64) >> 7);
    if (cw < 0) cw = 0;
    if (rw < 0) rw = 0;
    cw *= spatial;
    rw *= spatial;
    cnum += a*cw;
    rnum += b*rw;
    cden += cw;
    rden += rw;
    int diff = a-b;
    signed_sum += diff;
    if (diff < 0) diff = -diff;
    local_sum += diff;
    local_hits += diff > 3*t;
}
int cf = (cnum + cden/2) / cden;
int rf = (rnum + rden/2) / rden;
int center = c-r;
if (center < 0) center = -center;
if (signed_sum < 0) signed_sum = -signed_sum;
int motion = (2*center + (local_sum+4)/9 + (signed_sum+4)/9 + 2*local_hits + 2) / 4;
int low = t;
int high = 3*t;
int confidence = 0;
if (p[18] == 0 && motion < high) {
    confidence = motion <= low ? 128 : ((high-motion)*128 + t)/(2*t);
}
return cf + (rf << 10) + (confidence << 20);
