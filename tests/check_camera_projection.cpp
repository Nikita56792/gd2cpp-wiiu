#include "scene/special_nodes.h"
#include <cassert>
#include <cmath>
#include <iostream>
Vec3 gd_camera_ray_origin(const Vec2&) {return {};}
Vec3 gd_camera_project_position(const Vec2&,float) {return {};}
int main() {
    CameraNode cam;cam.fov=58.5f;cam.position={4,8,12};cam.scale={1.4f,.7f,2.f};
    cam.rotation_degrees={-35,20,4};cam.h_offset=.3f;cam.v_offset=-.2f;
    for(float y:{0.f,20.f,270.f,520.f,540.f}) for(float x:{0.f,20.f,480.f,940.f,960.f}) {
        const Vec3 world=cameraProjectPosition(cam,{x,y},20.f);
        const Mat4 vp=mat4_multiply(cam.getProjectionMatrix(960.f/540.f),cam.getViewMatrix());
        const Vec4 ndc=mat4_transformVec4(vp,{world.x,world.y,world.z,1});
        const float px=(ndc.x/ndc.w+1)*480.f,py=(1-ndc.y/ndc.w)*270.f;
        assert(std::abs(px-x)<.003f && std::abs(py-y)<.003f);
    }
    std::cout<<"PASS: 25 edge/center rays match rendered scaled/rotated camera with offsets\n";
}
