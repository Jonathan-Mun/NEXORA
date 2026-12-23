// Emplacements par défaut et création sécurisée des dossiers privés.
#pragma once
#include <sys/stat.h>
#include <unistd.h>

#include <cerrno>
#include <cstdlib>
#include <cstring>
#include <string>

inline std::string home_dir() {
    const char* h = getenv("HOME");
    return h && *h ? h : "";
}

inline std::string default_dir() {
    if (const char* d = getenv("NEXORA_VISION_DIR")) {
        if (*d) return d;
    }
    return home_dir() + "/.pilote/vision";
}

inline std::string default_sock() {
    if (const char* s = getenv("NEXORA_VISION_SOCK")) {
        if (*s) return s;
    }
    if (const char* x = getenv("XDG_RUNTIME_DIR")) {
        if (*x) return std::string(x) + "/nexora-vision.sock";
    }
    return home_dir() + "/.pilote/nexora-vision.sock";  // jamais /tmp : lisible par tous
}

// Crée le dossier (et son parent direct) en 0700 ; refuse un lien symbolique ou un dossier d'un autre utilisateur.
inline bool ensure_private_dir(const std::string& path, std::string& err) {
    auto slash = path.rfind('/');
    if (slash != std::string::npos && slash > 0) {
        std::string parent = path.substr(0, slash);
        if (mkdir(parent.c_str(), 0700) != 0 && errno != EEXIST) {
            err = "création de " + parent + " impossible: " + strerror(errno);
            return false;
        }
    }
    if (mkdir(path.c_str(), 0700) != 0 && errno != EEXIST) {
        err = "création de " + path + " impossible: " + strerror(errno);
        return false;
    }
    struct stat st;
    if (lstat(path.c_str(), &st) != 0 || !S_ISDIR(st.st_mode)) {
        err = path + " n'est pas un dossier (ou est un lien symbolique)";
        return false;
    }
    if (st.st_uid != geteuid()) {
        err = path + " appartient à un autre utilisateur";
        return false;
    }
    if ((st.st_mode & 077) != 0) chmod(path.c_str(), 0700);
    return true;
}
