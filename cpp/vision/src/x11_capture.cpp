#include "x11_capture.hpp"

#include <X11/Xatom.h>
#include <X11/Xlib.h>
#include <X11/Xutil.h>

#include <algorithm>
#include <cstring>

namespace {
int g_x_error = 0;
int on_x_error(Display*, XErrorEvent* e) {
    g_x_error = e->error_code;  // BadWindow, BadMatch... : on laisse l'appelant décider
    return 0;
}

bool little_endian() {
    const uint16_t one = 1;
    return *reinterpret_cast<const uint8_t*>(&one) == 1;
}

int shift_of(unsigned long mask) {
    int s = 0;
    while (mask && !(mask & 1)) {
        mask >>= 1;
        ++s;
    }
    return s;
}

int bits_of(unsigned long mask) {
    int n = 0;
    for (mask >>= shift_of(mask); mask & 1; mask >>= 1) ++n;
    return n;
}
}  // namespace

struct X11Capturer::Impl {
    Display* dpy = nullptr;
    Window root = 0;
    int screen = 0;
    Atom net_active = 0, net_list = 0, net_name = 0, utf8 = 0;
};

X11Capturer::~X11Capturer() {
    if (d_) {
        if (d_->dpy) XCloseDisplay(d_->dpy);
        delete d_;
    }
}

bool X11Capturer::open(std::string& err) {
    if (d_) return true;
    Display* dpy = XOpenDisplay(nullptr);
    if (!dpy) {
        err = "impossible d'ouvrir l'affichage X11 (DISPLAY absent ou refusé)";
        return false;
    }
    XSetErrorHandler(on_x_error);
    d_ = new Impl;
    d_->dpy = dpy;
    d_->screen = DefaultScreen(dpy);
    d_->root = RootWindow(dpy, d_->screen);
    d_->net_active = XInternAtom(dpy, "_NET_ACTIVE_WINDOW", False);
    d_->net_list = XInternAtom(dpy, "_NET_CLIENT_LIST", False);
    d_->net_name = XInternAtom(dpy, "_NET_WM_NAME", False);
    d_->utf8 = XInternAtom(dpy, "UTF8_STRING", False);
    sw_ = DisplayWidth(dpy, d_->screen);
    sh_ = DisplayHeight(dpy, d_->screen);
    return true;
}

bool X11Capturer::grab(Rect r, Frame& out, std::string& err) {
    if (!d_) {
        err = "affichage non ouvert";
        return false;
    }
    int x0 = std::max(0, r.x), y0 = std::max(0, r.y);
    int x1 = std::min(sw_, r.x + r.w), y1 = std::min(sh_, r.y + r.h);
    if (x1 <= x0 || y1 <= y0) {
        err = "zone hors de l'écran";
        return false;
    }
    int w = x1 - x0, h = y1 - y0;
    g_x_error = 0;
    XImage* img = XGetImage(d_->dpy, d_->root, x0, y0, static_cast<unsigned>(w), static_cast<unsigned>(h), AllPlanes, ZPixmap);
    XSync(d_->dpy, False);
    if (!img || g_x_error) {
        if (img) XDestroyImage(img);
        err = "XGetImage a échoué";
        return false;
    }
    out.w = w;
    out.h = h;
    out.rgb.resize(static_cast<size_t>(w) * h * 3);

    const bool fast = img->bits_per_pixel == 32 && img->red_mask == 0xff0000 && img->green_mask == 0xff00 &&
                      img->blue_mask == 0xff && (img->byte_order == LSBFirst) == little_endian();
    if (fast) {
        for (int y = 0; y < h; ++y) {
            const uint32_t* src = reinterpret_cast<const uint32_t*>(img->data + static_cast<size_t>(y) * img->bytes_per_line);
            uint8_t* dst = &out.rgb[static_cast<size_t>(y) * w * 3];
            for (int x = 0; x < w; ++x, dst += 3) {
                uint32_t p = src[x];
                dst[0] = static_cast<uint8_t>(p >> 16);
                dst[1] = static_cast<uint8_t>(p >> 8);
                dst[2] = static_cast<uint8_t>(p);
            }
        }
    } else {  // chemin générique (profondeurs 16/24 bits, masques inhabituels) : plus lent
        const int rs = shift_of(img->red_mask), gs = shift_of(img->green_mask), bs = shift_of(img->blue_mask);
        const int rb = bits_of(img->red_mask), gb = bits_of(img->green_mask), bb = bits_of(img->blue_mask);
        auto scale8 = [](unsigned long v, int bits) -> uint8_t {
            return bits <= 0 ? 0 : static_cast<uint8_t>(v * 255 / ((1UL << bits) - 1));
        };
        for (int y = 0; y < h; ++y) {
            uint8_t* dst = &out.rgb[static_cast<size_t>(y) * w * 3];
            for (int x = 0; x < w; ++x, dst += 3) {
                unsigned long p = XGetPixel(img, x, y);
                dst[0] = scale8((p & img->red_mask) >> rs, rb);
                dst[1] = scale8((p & img->green_mask) >> gs, gb);
                dst[2] = scale8((p & img->blue_mask) >> bs, bb);
            }
        }
    }
    XDestroyImage(img);
    return true;
}

bool X11Capturer::pointer(int& x, int& y) {
    if (!d_) return false;
    Window rr, cr;
    int wx, wy;
    unsigned mask;
    return XQueryPointer(d_->dpy, d_->root, &rr, &cr, &x, &y, &wx, &wy, &mask) != 0;
}

static bool get_longs(Display* d, Window w, Atom prop, Atom type, std::vector<long>& out) {
    Atom at;
    int fmt;
    unsigned long n, after;
    unsigned char* data = nullptr;
    g_x_error = 0;
    int st = XGetWindowProperty(d, w, prop, 0, 1 << 14, False, type, &at, &fmt, &n, &after, &data);
    if (st != Success || g_x_error || !data) {
        if (data) XFree(data);
        return false;
    }
    bool ok = fmt == 32 && at == type;
    if (ok) {
        const long* p = reinterpret_cast<const long*>(data);
        out.assign(p, p + n);
    }
    XFree(data);
    return ok;
}

static std::string window_title(Display* d, Window w, Atom net_name, Atom utf8) {
    Atom at;
    int fmt;
    unsigned long n, after;
    unsigned char* data = nullptr;
    g_x_error = 0;
    if (XGetWindowProperty(d, w, net_name, 0, 1 << 10, False, utf8, &at, &fmt, &n, &after, &data) == Success && data && n) {
        std::string s(reinterpret_cast<char*>(data), n);
        XFree(data);
        return s;
    }
    if (data) XFree(data);
    char* name = nullptr;
    if (XFetchName(d, w, &name) && name) {
        std::string s(name);
        XFree(name);
        return s;
    }
    return "";
}

bool X11Capturer::window_rect(unsigned long id, Rect& r) {
    if (!d_ || !id) return false;
    XWindowAttributes a;
    g_x_error = 0;
    if (!XGetWindowAttributes(d_->dpy, static_cast<Window>(id), &a) || g_x_error) return false;
    if (a.map_state != IsViewable) return false;
    int x = 0, y = 0;
    Window child;
    if (!XTranslateCoordinates(d_->dpy, static_cast<Window>(id), d_->root, 0, 0, &x, &y, &child) || g_x_error) return false;
    r = Rect{x, y, a.width, a.height};
    return true;
}

bool X11Capturer::active_window(WinInfo& w) {
    if (!d_) return false;
    std::vector<long> v;
    if (!get_longs(d_->dpy, d_->root, d_->net_active, XA_WINDOW, v) || v.empty() || v[0] == 0) return false;
    w.id = static_cast<unsigned long>(v[0]);
    w.active = true;
    w.title = window_title(d_->dpy, static_cast<Window>(w.id), d_->net_name, d_->utf8);
    return window_rect(w.id, w.r);
}

std::vector<WinInfo> X11Capturer::windows() {
    std::vector<WinInfo> out;
    if (!d_) return out;
    std::vector<long> ids;
    if (!get_longs(d_->dpy, d_->root, d_->net_list, XA_WINDOW, ids)) return out;
    WinInfo act;
    unsigned long active_id = active_window(act) ? act.id : 0;
    for (long id : ids) {
        WinInfo w;
        w.id = static_cast<unsigned long>(id);
        if (!window_rect(w.id, w.r)) continue;  // fenêtres réduites ou disparues : ignorées
        w.title = window_title(d_->dpy, static_cast<Window>(w.id), d_->net_name, d_->utf8);
        w.active = (w.id == active_id);
        out.push_back(std::move(w));
    }
    return out;
}
