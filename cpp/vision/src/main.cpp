// nexora-vision : agent de vision de NEXORA.
//   serve    : démon (socket Unix, JSON par ligne) utilisé par le Cerveau et l'interface graphique
//   capture  : capture ponctuelle en ligne de commande (écran, région, fenêtre)
//   info / windows : état de l'affichage, liste des fenêtres
#include <cstdio>
#include <cstring>
#include <string>
#include <vector>

#include "json.hpp"
#include "paths.hpp"
#include "server.hpp"
#include "service.hpp"

static void usage() {
    fputs(
        "nexora-vision — agent de vision NEXORA\n\n"
        "  nexora-vision serve   [--sock CHEMIN] [--dir DOSSIER]\n"
        "  nexora-vision capture [--out FICHIER.png] [--region X,Y,L,H] [--window active|ID]\n"
        "                        [--scale 0.5] [--max-side 1600] [--dir DOSSIER]\n"
        "  nexora-vision info\n"
        "  nexora-vision windows\n\n"
        "Variables : NEXORA_VISION_SOCK, NEXORA_VISION_DIR\n",
        stderr);
}

static bool parse_region(const std::string& s, std::string& json_array) {
    int v[4];
    if (sscanf(s.c_str(), "%d,%d,%d,%d", &v[0], &v[1], &v[2], &v[3]) != 4) return false;
    json_array = "[" + std::to_string(v[0]) + "," + std::to_string(v[1]) + "," + std::to_string(v[2]) + "," + std::to_string(v[3]) + "]";
    return true;
}

int main(int argc, char** argv) {
    std::string cmd = argc > 1 ? argv[1] : "";
    if (cmd.empty() || cmd == "-h" || cmd == "--help" || cmd == "help") {
        usage();
        return cmd.empty() ? 2 : 0;
    }
    std::string sock = default_sock(), dir = default_dir(), out;
    std::string region_json, window, scale, max_side;
    for (int i = 2; i < argc; ++i) {
        std::string a = argv[i];
        auto next = [&](std::string& dst) {
            if (i + 1 >= argc) {
                fprintf(stderr, "nexora-vision: valeur manquante après %s\n", a.c_str());
                return false;
            }
            dst = argv[++i];
            return true;
        };
        if (a == "--sock") { if (!next(sock)) return 2; }
        else if (a == "--dir") { if (!next(dir)) return 2; }
        else if (a == "--out") { if (!next(out)) return 2; }
        else if (a == "--window") { if (!next(window)) return 2; }
        else if (a == "--scale") { if (!next(scale)) return 2; }
        else if (a == "--max-side") { if (!next(max_side)) return 2; }
        else if (a == "--region") {
            std::string r;
            if (!next(r)) return 2;
            if (!parse_region(r, region_json)) {
                fprintf(stderr, "nexora-vision: --region attend X,Y,L,H\n");
                return 2;
            }
        } else {
            fprintf(stderr, "nexora-vision: option inconnue: %s\n", a.c_str());
            usage();
            return 2;
        }
    }

    std::string err;
    if (!ensure_private_dir(dir, err)) {
        fprintf(stderr, "nexora-vision: %s\n", err.c_str());
        return 1;
    }

    if (cmd == "serve") {
        Service svc({dir, /*allow_out=*/false});
        svc.clean_dir();
        if (!ensure_private_dir(sock.substr(0, sock.rfind('/')), err)) {
            fprintf(stderr, "nexora-vision: %s\n", err.c_str());
            return 1;
        }
        return run_server(svc, sock);
    }

    // Commandes ponctuelles : même moteur, mais --out est autorisé (c'est vous qui lancez la commande).
    Service svc({dir, /*allow_out=*/true});
    std::string req;
    if (cmd == "info") req = "{\"cmd\":\"info\"}";
    else if (cmd == "windows") req = "{\"cmd\":\"windows\"}";
    else if (cmd == "capture") {
        nj::Out o;
        o.str("cmd", "capture");
        if (!region_json.empty()) o.raw("region", region_json);
        if (window == "active") o.str("target", "active_window");
        else if (!window.empty()) o.raw("window_id", window);
        if (!scale.empty()) o.raw("scale", scale);
        if (!max_side.empty()) o.raw("max_side", max_side);
        if (!out.empty()) o.str("out", out);
        req = o.done();
    } else {
        usage();
        return 2;
    }
    nj::Value v;
    if (!nj::parse(req, v, err)) {  // un --scale ou --window mal formé tombe ici
        fprintf(stderr, "nexora-vision: arguments invalides (%s)\n", err.c_str());
        return 2;
    }
    std::string reply = svc.handle(v);
    puts(reply.c_str());
    return reply.find("\"ok\":true") != std::string::npos ? 0 : 1;
}
