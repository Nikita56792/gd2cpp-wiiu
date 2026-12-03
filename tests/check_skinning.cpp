#include "content/skin_loader.h"
#include "content/layout_loader.h"
#include "content/mesh_loader.h"
#include "scene/node.h"
#include "scene/visible_bounds.h"
#include "core/godot_json.h"
#include <unordered_map>
#include <functional>
#include <sstream>
#include <cassert>
#include <cmath>
#include <filesystem>
#include <fstream>
#include <iostream>
using namespace content;
Vec3 gd_camera_ray_origin(const Vec2&) { return {}; }
Vec3 gd_camera_project_position(const Vec2&,float) { return {}; }
int main(int argc,char** argv) {
    const Vec3 lo{-1,-1,-1},hi{1,1,1};
    assert(visibleBounds(lo,hi,mat4_translate({0,0,-5}),60,16.f/9,.1f,100));
    assert(!visibleBounds(lo,hi,mat4_translate({0,0,5}),60,16.f/9,.1f,100));
    assert(!visibleBounds(lo,hi,mat4_translate({100,0,-5}),60,16.f/9,.1f,100));
    Mat4 shear=mat4_translate({0,0,-5}); shear.m[0]=-2; shear.m[4]=4; shear.m[9]=.5f;
    assert(visibleBounds(lo,hi,shear,60,16.f/9,.1f,100));
    // A huge box intersects the frustum even when all its corners are offscreen.
    assert(visibleBounds({-100,-100,-100},{100,100,-1},Mat4::identity(),60,16.f/9,.1f,100));
    SkinVertex v; v.position={2,1,0}; v.normal={0,1,0};
    v.bones[0]=0; v.weights[0]=.25f; v.bones[1]=1; v.weights[1]=.75f;
    std::vector<Mat4> palette{Mat4::identity(),mat4_translate({4,0,0})};
    Vec3 p,n;
    assert(deformSkinVertex(v,4,palette,p,n));
    assert(std::abs(p.x-5)<1e-6f && std::abs(p.y-1)<1e-6f && n==v.normal);
    palette[1]=Mat4::identity();
    palette[1].m[0]=0; palette[1].m[1]=1; palette[1].m[4]=-1; palette[1].m[5]=0;
    assert(deformSkinVertex(v,4,palette,p,n));
    assert(std::abs(p.x+.25f)<1e-5f && std::abs(p.y-1.75f)<1e-5f);
    assert(std::abs(n.length()-1)<1e-6f);
    // Near-rigid weights still carry other bones (do not discard small motion).
    v.weights[0]=.9995f; v.weights[1]=.0005f;
    palette[1]=mat4_translate({1000,0,0});
    assert(deformSkinVertex(v,4,palette,p,n));
    assert(std::abs(p.x-2.5f)<1e-5f);
    v.bones[1]=2; assert(!deformSkinVertex(v,4,palette,p,n));
    if(argc==2) {
        int files=0, vertices=0;
        for(const auto& file:std::filesystem::directory_iterator(argv[1])) {
            if(file.path().extension()!=".skin") continue;
            SkinData data; std::string error;
            if(!loadSkinFromFile(file.path().string(),data,error)) { std::cerr<<error<<'\n';return 1; }
            assert(data.influences==4 || data.influences==8);
            std::vector<Mat4> poses(256);
            for (size_t joint=0;joint<poses.size();++joint) {
                poses[joint]=mat4_multiply(mat4_translate({float(joint)*.17f,-2,3}),mat4_scale({1.1f,.75f,1.3f}));
                poses[joint].m[1]=.13f; poses[joint].m[8]=-.21f;
            }
            Vec3 poseLower{},poseUpper{};
            assert(skinPoseBounds(data,poses,poseLower,poseUpper));
            for(const auto& vertex:data.vertices) {
                Vec3 expectedP{},expectedN{},actualP{},actualN{};
                for (unsigned influence=0;influence<data.influences;++influence) {
                    const float weight=vertex.weights[influence]; if (!weight) continue;
                    const auto& m=poses.at(vertex.bones[influence]);
                    const auto p=mat4_transformVec4(m,{vertex.position.x,vertex.position.y,vertex.position.z,1});
                    const auto n=mat4_transformVec4(m,{vertex.normal.x,vertex.normal.y,vertex.normal.z,0});
                    expectedP=expectedP+Vec3{p.x,p.y,p.z}*weight; expectedN=expectedN+Vec3{n.x,n.y,n.z}*weight;
                }
                expectedN=expectedN.normalize();
                assert(deformSkinVertex(vertex,data.influences,poses,actualP,actualN));
                // Affine-matrix fusion changes float summation order. MP meshes reach
                // hundreds of units: allow float-relative error as well as the tiny absolute floor.
                const float scale = std::max({std::abs(expectedP.x), std::abs(expectedP.y), std::abs(expectedP.z), 1.0f});
                assert((actualP-expectedP).length()<.00003f+scale*3e-7f && (actualN-expectedN).length()<.00003f);
                assert(actualP.x>=poseLower.x && actualP.y>=poseLower.y && actualP.z>=poseLower.z);
                assert(actualP.x<=poseUpper.x && actualP.y<=poseUpper.y && actualP.z<=poseUpper.z);
                float sum=0; for(unsigned i=0;i<data.influences;++i) sum+=vertex.weights[i];
                assert(std::abs(sum-1)<.01f);
            }
            vertices+=data.vertices.size(); ++files;
        }
        std::cout<<"Skin assets: "<<files<<" surfaces / "<<vertices<<" vertices PASS\n";
        assert(files>=5);
        const auto contentRoot=std::filesystem::path(argv[1]).parent_path().parent_path();
        SceneLayout layout; std::string error;
        assert(loadSceneLayoutFromFile((contentRoot/"scenes/main.layout").string(),layout,error));
        for(const auto& skin:layout.skins) {
            SkinData data;
            assert(loadSkinFromFile((contentRoot/"assets/skins"/skin.file).string(),data,error));
            auto instance=std::find_if(layout.instances.begin(),layout.instances.end(),[&](const auto& node){return node.path==skin.path;});
            assert(instance!=layout.instances.end());
            std::unique_ptr<Mesh> mesh;
            assert(loadMeshFromFile((contentRoot/"assets/meshes"/instance->meshFile).string(),mesh,error));
            assert(mesh->vertices.size()==data.vertices.size());
            for(size_t i=0;i<data.vertices.size();++i) {
                assert(mesh->vertices[i].pos==data.vertices[i].position);
                assert(mesh->vertices[i].normal==data.vertices[i].normal);
                assert(mesh->vertices[i].uv==data.vertices[i].uv);
            }
        }
        std::cout<<"Godot positions, authored normals and UVs match native character meshes exactly PASS\n";
        Node root;
        std::unordered_map<std::string,Node*> paths{{"",&root},{".",&root}};
        std::function<Node*(const std::string&)> ensure = [&](const std::string& path) -> Node* {
            if(auto it=paths.find(path); it!=paths.end()) return it->second;
            const auto slash=path.rfind('/');
            Node* parent=ensure(slash==std::string::npos ? "" : path.substr(0,slash));
            auto node=std::make_unique<Node>(); node->name=slash==std::string::npos ? path : path.substr(slash+1);
            Node* raw=node.get(); parent->addChild(std::move(node)); paths[path]=raw; return raw;
        };
        for(const auto& node:layout.nodes) ensure(node.path)->setLocalTransformMatrix(transform3DToMat4(node.transform));
        for(const auto& node:layout.instances) ensure(node.path)->setLocalTransformMatrix(transform3DToMat4(node.transform));
        for(const auto& pose:layout.bonePoses) {
            Node* bone=ensure(pose.skeleton+"/__bones")->findChild(pose.bone);
            assert(bone); bone->setLocalTransformMatrix(transform3DToMat4(pose.transform));
        }
        std::ifstream referenceFile("tools/wiiu_port/build/scene_manifests/main.skins.json");
        std::ostringstream text; text<<referenceFile.rdbuf();
        Variant reference=JSON::parse_string(text.str());
        int points=0;
        for(const auto& record:reference["skins"]) {
            const std::string owner=record.get("owner").asString();
            auto skin=std::find_if(layout.skins.begin(),layout.skins.end(),[&](const auto& item){return item.path==owner;});
            assert(skin!=layout.skins.end());
            SkinData data;
            assert(loadSkinFromFile((contentRoot/"assets/skins"/skin->file).string(),data,error));
            Node* skeleton=ensure(skin->skeleton);
            Node* boneRoot=ensure(skin->skeleton+"/__bones");
            const Mat4 inverseSkeleton=mat4_affineInverse(skeleton->getGlobalTransform());
            std::vector<Mat4> matrices;
            for(const auto& bind:skin->binds) {
                Node* bone=boneRoot->findChild(bind.bone); assert(bone);
                matrices.push_back(mat4_multiply(mat4_multiply(inverseSkeleton,bone->getGlobalTransform()),transform3DToMat4(bind.transform)));
            }
            for(const auto& sample:record.get("reference_samples")) {
                const size_t index=sample.get("index").asInt();
                const auto expected=sample.get("position");
                Vec3 p,n; assert(deformSkinVertex(data.vertices.at(index),data.influences,matrices,p,n));
                const Vec3 target{expected[0].asFloat(),expected[1].asFloat(),expected[2].asFloat()};
                if((p-target).length()>.01f) {
                    std::cerr<<"Godot skin pose mismatch "<<owner<<" vertex "<<index<<": "<<p.x<<","<<p.y<<","<<p.z<<" != "<<target.x<<","<<target.y<<","<<target.z<<"\n"; return 1;
                }
                ++points;
            }
        }
        assert(points>=6);
        std::cout<<"Godot skin poses: "<<points<<" character vertex samples matched PASS\n";


    }
    std::cout<<"Weighted transforms, normals and invalid joint rejection PASS\n";
}
