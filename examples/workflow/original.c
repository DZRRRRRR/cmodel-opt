// The original point kernel body. p[0] is the input sample; t is black level.
int sample = p[0];
if (sample < 0) sample = 0;
if (sample > 1023) sample = 1023;
int signal = sample - t;
if (signal < 0) signal = 0;
int result = (3 * signal + 1) / 2;
return result > 1023 ? 1023 : result;
