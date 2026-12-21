#include "vision_contract.hpp"

namespace nexora::vision {

class StubVisionCaptureModule final : public IVisionCaptureModule {
 public:
  CaptureFrame capture(const std::string& request_id) override {
    return CaptureFrame{request_id, "/tmp/nexora_frame_stub.png", 1920, 1080, {}};
  }

  std::vector<RegionOfInterest> split_rois(const CaptureFrame& frame) const override {
    return {
        {"roi_top", "barre_navigation", 0, 0, frame.screen_width, 120},
        {"roi_main", "contenu_central", 0, 120, frame.screen_width, frame.screen_height - 120},
    };
  }
};

}  // namespace nexora::vision
