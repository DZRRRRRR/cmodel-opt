const int c = p[4];
const int r = p[13];
int cacc = 0;
int racc = 0;
const int center_diff = c-r;
const int center = center_diff < 0 ? -center_diff : center_diff;
int local_sum = center;
int signed_sum = center_diff;
int local_hits = center > 3*t;
for (int i=0; i<9; ++i) {
    if (i != 4) {
        const int a = p[i];
        const int b = p[9+i];
        const int ca = a-c;
        const int rb = b-r;
        cacc += (((ca+64) >> 7) == 0 ? ca : 0) * (i%2 + 1);
        racc += (((rb+64) >> 7) == 0 ? rb : 0) * (i%2 + 1);
        const int diff = a-b;
        const int magnitude = diff < 0 ? -diff : diff;
        signed_sum += diff;
        local_sum += magnitude;
        local_hits += magnitude > 3*t;
    }
}
const int cf = c + ((cacc + 8) >> 4);
const int rf = r + ((racc + 8) >> 4);
const int mean_bias = signed_sum < 0 ? -signed_sum : signed_sum;
const int motion = (2*center + (((local_sum+mean_bias+4)*3641) >> 15) + 2*local_hits + 2) / 4;
const int high = 3*t;
int confidence = 0;
if (p[18] == 0 && motion < high) {
    confidence = motion <= t ? 128 : ((high-motion)*128+t)/(2*t);
}
return cf + (rf << 10) + (confidence << 20);
