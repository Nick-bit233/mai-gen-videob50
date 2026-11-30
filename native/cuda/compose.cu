// The host passes the mapped decoder planes and the actual NVENC input planes.
// One thread owns a 2x2 block, including its single interleaved chroma sample.
struct Scene {
    const unsigned char *y, *uv, *layer;
    int yp, uvp, w, h, left, top, width, height, full, bt709;
    float brightness;
    int stretch;
};
struct RGB { float r, g, b; };

__device__ float sample(const unsigned char *p, int pitch, int width, int height,
                        float x, float y, int step, int channel) {
    x = fminf(fmaxf(x, 0.f), width - 1.f);
    y = fminf(fmaxf(y, 0.f), height - 1.f);
    int ix = (int)x, iy = (int)y;
    int jx = min(ix + 1, width - 1), jy = min(iy + 1, height - 1);
    const unsigned char *a = p + iy*pitch + channel, *b = p + jy*pitch + channel;
    float fx = x - ix, fy = y - iy;
    float t = a[ix*step] + fx*(a[jx*step]-a[ix*step]);
    float u = b[ix*step] + fx*(b[jx*step]-b[ix*step]);
    return t + fy*(u-t);
}

__device__ float clamp8(float v) { return fminf(255.f, fmaxf(0.f, v)); }

__device__ RGB paint(const Scene &s, int x, int y, int stride) {
    const uchar4 art = reinterpret_cast<const uchar4*>(s.layer)[y*stride+x];
    RGB c = {(float)art.x, (float)art.y, (float)art.z};
    if (art.w == 255 || !s.y || x < s.left || y < s.top ||
        x >= s.left+s.width || y >= s.top+s.height) return c;
    // Info backgrounds fill the canvas; game footage is center-cropped.
    float scale = fminf((float)s.w/s.width, (float)s.h/s.height);
    float sx = (x-s.left+.5f)*scale + .5f*(s.w-scale*s.width)-.5f;
    float sy = (y-s.top+.5f)*scale + .5f*(s.h-scale*s.height)-.5f;
    if (s.stretch) {
        sx = (x-s.left+.5f)*s.w/s.width-.5f;
        sy = (y-s.top+.5f)*s.h/s.height-.5f;
    }
    float luma = sample(s.y,s.yp,s.w,s.h,sx,sy,1,0);
    int cw = (s.w+1)/2, ch = (s.h+1)/2;
    float u = sample(s.uv,s.uvp,cw,ch,(sx-.5f)*.5f,(sy-.5f)*.5f,2,0)-128.f;
    float v = sample(s.uv,s.uvp,cw,ch,(sx-.5f)*.5f,(sy-.5f)*.5f,2,1)-128.f;
    if (!s.full) { luma = (luma-16.f)*(255.f/219.f); u *= 255.f/224.f; v *= 255.f/224.f; }
    float r = clamp8(luma + (s.bt709 ? 1.5748f : 1.402f)*v);
    float g = clamp8(luma - (s.bt709 ? .187324f : .344136f)*u - (s.bt709 ? .468124f : .714136f)*v);
    float b = clamp8(luma + (s.bt709 ? 1.8556f : 1.772f)*u);
    float alpha = art.w/255.f, weight = (1.f-alpha)*s.brightness;
    return {c.r*alpha+r*weight,c.g*alpha+g*weight,c.b*alpha+b*weight};
}

extern "C" __global__ void compose(Scene first, Scene second, float mix,
                                    unsigned char *yplane, unsigned char *uvplane,
                                    int yp, int uvp, int width, int height) {
    int x = 2*(blockIdx.x*blockDim.x+threadIdx.x), y = 2*(blockIdx.y*blockDim.y+threadIdx.y);
    if (x >= width || y >= height) return;
    float us = 0.f, vs = 0.f;
    for (int dy=0; dy<2; ++dy) for (int dx=0; dx<2; ++dx) {
        RGB c = paint(first,x+dx,y+dy,width);
        if (mix > 0.f) {
            RGB b = paint(second,x+dx,y+dy,width);
            c.r += mix*(b.r-c.r); c.g += mix*(b.g-c.g); c.b += mix*(b.b-c.b);
        }
        float luma = .2126f*c.r+.7152f*c.g+.0722f*c.b;
        yplane[(y+dy)*yp+x+dx] = (unsigned char)__float2int_rn(16.f+luma*(219.f/255.f));
        us += (c.b-luma)/1.8556f; vs += (c.r-luma)/1.5748f;
    }
    uvplane[(y/2)*uvp+x] = (unsigned char)__float2int_rn(128.f+us*(56.f/255.f));
    uvplane[(y/2)*uvp+x+1] = (unsigned char)__float2int_rn(128.f+vs*(56.f/255.f));
}
