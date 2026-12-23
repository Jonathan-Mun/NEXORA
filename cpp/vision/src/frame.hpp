// Image en mémoire (RGB 8 bits) et opérations de base : réduction, empreinte de changement, base64.
#pragma once
#include <algorithm>
#include <cmath>
#include <cstdint>
#include <string>
#include <vector>

struct Rect {
    int x = 0, y = 0, w = 0, h = 0;
};

struct Frame {
    int w = 0, h = 0;
    std::vector<uint8_t> rgb;  // w*h*3 octets, ligne par ligne
    bool empty() const { return w <= 0 || h <= 0 || rgb.size() < static_cast<size_t>(w) * h * 3; }
};

// Taille finale : facteur d'échelle (0..1] puis plus grand côté limité à max_side (0 = pas de limite).
inline void fit_size(int w, int h, double scale, int max_side, int& dw, int& dh) {
    double s = (scale > 0 && scale <= 1.0) ? scale : 1.0;
    double m = std::max(w, h) * s;
    if (max_side > 0 && m > max_side) s *= max_side / m;
    dw = std::max(1, static_cast<int>(std::lround(w * s)));
    dh = std::max(1, static_cast<int>(std::lround(h * s)));
}

// Réduction par moyenne de zone (propre pour le texte et les icônes).
inline Frame resize_box(const Frame& s, int dw, int dh) {
    Frame d;
    d.w = dw;
    d.h = dh;
    d.rgb.resize(static_cast<size_t>(dw) * dh * 3);
    for (int y = 0; y < dh; ++y) {
        int sy0 = static_cast<int>(static_cast<int64_t>(y) * s.h / dh);
        int sy1 = std::min(s.h, std::max(sy0 + 1, static_cast<int>(static_cast<int64_t>(y + 1) * s.h / dh)));
        for (int x = 0; x < dw; ++x) {
            int sx0 = static_cast<int>(static_cast<int64_t>(x) * s.w / dw);
            int sx1 = std::min(s.w, std::max(sx0 + 1, static_cast<int>(static_cast<int64_t>(x + 1) * s.w / dw)));
            uint32_t r = 0, g = 0, b = 0, n = 0;
            for (int yy = sy0; yy < sy1; ++yy) {
                const uint8_t* p = &s.rgb[(static_cast<size_t>(yy) * s.w + sx0) * 3];
                for (int xx = sx0; xx < sx1; ++xx, p += 3) {
                    r += p[0];
                    g += p[1];
                    b += p[2];
                    ++n;
                }
            }
            uint8_t* q = &d.rgb[(static_cast<size_t>(y) * dw + x) * 3];
            q[0] = static_cast<uint8_t>(r / n);
            q[1] = static_cast<uint8_t>(g / n);
            q[2] = static_cast<uint8_t>(b / n);
        }
    }
    return d;
}

// Grille de luminance 96x54 (moyenne de 16 échantillons par case) : sert à détecter qu'un écran a changé.
constexpr int kGridW = 96, kGridH = 54;

inline std::vector<uint8_t> luma_grid(const Frame& f) {
    std::vector<uint8_t> g(static_cast<size_t>(kGridW) * kGridH, 0);
    if (f.empty()) return g;
    for (int gy = 0; gy < kGridH; ++gy) {
        int y0 = static_cast<int>(static_cast<int64_t>(gy) * f.h / kGridH);
        int y1 = std::max(y0 + 1, static_cast<int>(static_cast<int64_t>(gy + 1) * f.h / kGridH));
        for (int gx = 0; gx < kGridW; ++gx) {
            int x0 = static_cast<int>(static_cast<int64_t>(gx) * f.w / kGridW);
            int x1 = std::max(x0 + 1, static_cast<int>(static_cast<int64_t>(gx + 1) * f.w / kGridW));
            uint32_t sum = 0;
            for (int j = 0; j < 4; ++j) {
                int sy = std::min(f.h - 1, y0 + (y1 - y0) * (2 * j + 1) / 8);
                for (int i = 0; i < 4; ++i) {
                    int sx = std::min(f.w - 1, x0 + (x1 - x0) * (2 * i + 1) / 8);
                    const uint8_t* p = &f.rgb[(static_cast<size_t>(sy) * f.w + sx) * 3];
                    sum += (299u * p[0] + 587u * p[1] + 114u * p[2]) / 1000u;
                }
            }
            g[static_cast<size_t>(gy) * kGridW + gx] = static_cast<uint8_t>(sum / 16);
        }
    }
    return g;
}

// Part des cases dont la luminance a varié de plus de `delta`.
inline double changed_ratio(const std::vector<uint8_t>& a, const std::vector<uint8_t>& b, int delta = 8) {
    if (a.size() != b.size() || a.empty()) return 1.0;
    size_t n = 0;
    for (size_t i = 0; i < a.size(); ++i)
        if (std::abs(static_cast<int>(a[i]) - static_cast<int>(b[i])) > delta) ++n;
    return static_cast<double>(n) / static_cast<double>(a.size());
}

inline std::string grid_hash(const std::vector<uint8_t>& g) {
    uint64_t h = 1469598103934665603ULL;  // FNV-1a
    for (uint8_t v : g) {
        h ^= v;
        h *= 1099511628211ULL;
    }
    char buf[20];
    snprintf(buf, sizeof buf, "%016llx", static_cast<unsigned long long>(h));
    return buf;
}

inline std::string base64(const std::vector<uint8_t>& in) {
    static const char* T = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    std::string out;
    out.reserve((in.size() + 2) / 3 * 4);
    size_t i = 0;
    for (; i + 2 < in.size(); i += 3) {
        uint32_t v = (in[i] << 16) | (in[i + 1] << 8) | in[i + 2];
        out += T[v >> 18];
        out += T[(v >> 12) & 63];
        out += T[(v >> 6) & 63];
        out += T[v & 63];
    }
    if (i + 1 == in.size()) {
        uint32_t v = in[i] << 16;
        out += T[v >> 18];
        out += T[(v >> 12) & 63];
        out += "==";
    } else if (i + 2 == in.size()) {
        uint32_t v = (in[i] << 16) | (in[i + 1] << 8);
        out += T[v >> 18];
        out += T[(v >> 12) & 63];
        out += T[(v >> 6) & 63];
        out += '=';
    }
    return out;
}
