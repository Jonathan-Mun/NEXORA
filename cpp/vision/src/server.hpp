#pragma once
#include <string>

#include "service.hpp"

// Boucle d'événements (poll) : socket Unix 0600, un JSON par ligne, surveillance continue limitée à 5 FPS.
int run_server(Service& svc, const std::string& sock_path);
