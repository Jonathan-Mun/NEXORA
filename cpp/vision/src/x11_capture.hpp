#pragma once
#include <string>
#include <vector>

#include "frame.hpp"

struct WinInfo {
    unsigned long id = 0;
    std::string title;
    Rect r;
    bool active = false;
};

// Capture de l'écran sous X11 (XGetImage sur la fenêtre racine : ce que l'utilisateur voit à l'écran).
// Sous Wayland pur, cette voie ne voit que les applications XWayland.
class X11Capturer {
public:
    X11Capturer() = default;
    ~X11Capturer();
    X11Capturer(const X11Capturer&) = delete;
    X11Capturer& operator=(const X11Capturer&) = delete;

    bool open(std::string& err);
    int width() const { return sw_; }
    int height() const { return sh_; }

    bool grab(Rect r, Frame& out, std::string& err);  // r est ramené aux limites de l'écran
    bool pointer(int& x, int& y);
    bool active_window(WinInfo& w);
    bool window_rect(unsigned long id, Rect& r);
    std::vector<WinInfo> windows();

private:
    struct Impl;
    Impl* d_ = nullptr;
    int sw_ = 0, sh_ = 0;
};
