#pragma once
#include <cstdint>
#include <vector>

#include "frame.hpp"

// Encode une image RGB en PNG (libpng, compression rapide) dans un tampon mémoire.
bool encode_png(const Frame& f, std::vector<uint8_t>& out);
