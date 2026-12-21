#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace nexora::vision {

struct RegionOfInterest {
  std::string id;
  std::string label;
  std::int32_t x = 0;
  std::int32_t y = 0;
  std::int32_t width = 0;
  std::int32_t height = 0;
};

struct DetectedElement {
  std::string type;
  std::int32_t x = 0;
  std::int32_t y = 0;
  double confidence = 0.0;
  std::string roi_id;
};

struct CaptureFrame {
  std::string request_id;
  std::string capture_ref;
  std::int32_t screen_width = 0;
  std::int32_t screen_height = 0;
  std::vector<RegionOfInterest> regions;
};

class IVisionCaptureModule {
 public:
  virtual ~IVisionCaptureModule() = default;
  virtual CaptureFrame capture(const std::string& request_id) = 0;
  virtual std::vector<RegionOfInterest> split_rois(const CaptureFrame& frame) const = 0;
};

}  // namespace nexora::vision
