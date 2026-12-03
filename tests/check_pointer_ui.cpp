#include "ui/ui_input_router.h"
#include "content/layout_loader.h"
#include "scene/special_nodes.h"
#include "scene/authored_materials.h"
#include <cassert>
#include <iostream>
OpenBRGlobalData OpenBRGlobal;
Vec3 gd_camera_ray_origin(const Vec2&) { return {}; }
Vec3 gd_camera_project_position(const Vec2&,float) { return {}; }
int main(int argc, char** argv) {
    Node root;
    auto target=std::make_unique<Node>(); Node* button=target.get();
    button->ui.enabled=true; button->ui.typeName="Button";
    button->ui.right=100; button->ui.bottom=100;
    int clicks=0,focus=0;
    button->connect("pressed",[&]{++clicks;});
    button->connect("focus_entered",[&]{++focus;});
    root.addChild(std::move(target));
    UiInputRouter input; OpenBRGlobal.pointer_controls=true;
    input.pointer(&root,{50,50},true); input.pointer(&root,{50,50},false);
    assert(clicks==1 && focus==0);
    button->mouse_filter=2;
    input.pointer(&root,{50,50},true); input.pointer(&root,{50,50},false);
    assert(clicks==1 && focus==0);
    button->mouse_filter=0; button->disabled=true;
    input.pointer(&root,{50,50},true); input.pointer(&root,{50,50},false);
    assert(clicks==1);

    assert(argc==2); std::string error; content::SceneLayout scene;
    assert(content::loadSceneLayoutFromFile(std::string(argv[1])+"/scenes/main.layout",scene,error));
    bool ignored=false, barrel=false;
    for (const auto& ui:scene.uiNodes)
        if (ui.path=="Camera/dialogue UI/bracket ui/tabletop/m button_shotgun") ignored=ui.mouseFilter==2;
    for (const auto& link:scene.materialLinks)
        if (link.path=="tabletop parent/shotgun main parent/shotgun parent new/shotgun cut segment")
            barrel=link.overrideAll && link.material=="materials/overwrite.tres";
    assert(ignored && barrel);
    bool sourceDepth=false;
    for(const auto& material:scene.materials)
        if(material.id=="materials/overwrite.tres") sourceDepth=material.transparency==1 && material.depthDrawMode==1;
    assert(sourceDepth);
    assert(content::loadSceneLayoutFromFile(std::string(argv[1])+"/scenes/menu.layout",scene,error));
    bool darkCylinder=false;
    for (const auto& link:scene.materialLinks)
        if (link.path=="shell waterfall4/shell waterfall parent/Bone/MeshInstance3D")
            darkCylinder=link.overrideAll && link.material=="materials/mat_void.tres";
    assert(darkCylinder);
    content::SceneLayout menuMaterials=scene;
    menuMaterials.materialLinks.clear();
    for(auto link:scene.materialLinks) if(link.material=="materials/mat_void.tres") {
        link.path="cylinder"; menuMaterials.materialLinks.push_back(link); break;
    }
    Node menuRoot; auto cylinder=std::make_unique<MeshNode>(); auto* cylinderNode=cylinder.get();
    cylinder->name="cylinder"; menuRoot.addChild(std::move(cylinder));
    bindStaticAuthoredMaterials(menuRoot,menuMaterials);
    assert(cylinderNode->activeMaterial() && cylinderNode->activeMaterial()->albedo_color.x==0);

    assert(content::loadSceneLayoutFromFile(std::string(argv[1])+"/scenes/mp_lobby.layout",scene,error));
    bool parent=false, child=false;
    for(const auto& ui:scene.uiNodes) {
        if(ui.path=="ui/ui parent main/ui parent_match customization/round properties/box_number of rounds minus c")
            parent=ui.type=="NinePatchRect" && ui.left>150 && ui.patchMargins.x==1 && !ui.patchDrawCenter;
        if(ui.path=="ui/ui parent main/ui parent_match customization/round properties/box_number of rounds minus c/button_number of rounds minus c")
            child=ui.left>150 && ui.top>40;
    }
    assert(parent && child);
    // Reconstruct the authored Control chain; test the visible text span,
    // rather than the old, tiny rectangle's center (which hid the regression).
    Node uiRoot;
    auto ensure=[&](const std::string& path) {
        Node* current=&uiRoot; std::size_t begin=0;
        while(begin<path.size()) {
            auto end=path.find('/',begin); auto name=path.substr(begin,end-begin);
            Node* next=nullptr; for(auto& c:current->children) if(c->name==name) next=c.get();
            if(!next) {auto child=std::make_unique<Node>(); child->name=name; next=child.get();current->addChild(std::move(child));}
            current=next; if(end==std::string::npos) break; begin=end+1;
        }
        return current;
    };
    for(const auto& u:scene.uiNodes) {
        Node* n=ensure(u.path); n->ui.enabled=true; n->ui.typeName="Control";
        n->ui.left=u.left;n->ui.top=u.top;n->ui.right=u.right;n->ui.bottom=u.bottom;
        n->ui.scale2D=u.scale;n->ui.pivot=u.pivot;n->ui.authoredLayout=u.authoredLayout;
        n->ui.anchors=u.anchors;n->ui.offsets=u.offsets;n->ui.growH=u.growH;n->ui.growV=u.growV;
        n->ui.minimumByLocale=u.minimumByLocale;
    }
    for(const char* language:{"RU","EN","JA"}) {
        localization::locale=language;
        for(const char* leaf:{"revert to default label/button_revert to default","cancel changes/button_cancel changes","save changes and return/button_save changes and return"}) {
            auto* n=uiRoot.getNode(std::string("ui/ui parent main/ui parent_match customization/revert to default, cancel, save/")+leaf);
            assert(n && n->parent->ui.authoredLayout);
            const auto r=uiWorldRect(n);
            assert(r.right-r.left>80 && r.bottom-r.top>4);
            auto actual=std::make_shared<int>(0); n->connect("pressed",[actual]{++*actual;});n->ui.typeName="Button";
            UiInputRouter hitTest;
            for(float fraction:{.1f,.5f,.9f}) {
                Vec2 point{r.left+(r.right-r.left)*fraction,(r.top+r.bottom)*.5f};
                hitTest.pointer(&uiRoot,point,true);hitTest.pointer(&uiRoot,point,false);
            }
            assert(*actual==3);n->ui.typeName="Control";
        }
    }
    localization::locale="EN";
    assert(content::loadSceneLayoutFromFile(std::string(argv[1])+"/scenes/mp_main.layout",scene,error));
    int live=0,blank=0;std::string liveTexture,blankTexture;
    for(const auto& manager:scene.managers) for(const auto& binding:manager.bindings) {
        if(binding.field=="mat_live_default") {assert(binding.kind=="material");++live;}
        if(binding.field=="mat_blank_default") {assert(binding.kind=="material");++blank;}
    }
    for(const auto& material:scene.materials) {
        if(material.id=="multiplayer/materials/mp_mat_live_default.tres") liveTexture=material.texture;
        if(material.id=="multiplayer/materials/mp_mat_blank_default.tres") blankTexture=material.texture;
    }
    assert(live>=10 && blank>=10 && !liveTexture.empty() && !blankTexture.empty() && liveTexture!=blankTexture);
    content::SceneLayout jammer;
    assert(content::loadSceneLayoutFromFile(std::string(argv[1])+"/scenes/prefab_mp_item_jammer.layout",jammer,error));
    bool darkScreen=false;
    for(const auto& link:jammer.materialLinks) if(link.path=="__prefab/mesh_jammer/screen") {
        assert(link.overrideAll);
        for(const auto& material:jammer.materials) if(material.id==link.material) {
            assert(std::abs(material.albedo.x-.0862745f)<1e-6f && material.albedo.y==material.albedo.x && material.albedo.z==material.albedo.x);
            darkScreen=true;
        }
    }
    assert(darkScreen);
    unsigned blackProjectorCaps=0;
    for(const auto& link:scene.materialLinks) if(link.path.find("theater light rotation parent_001/MeshInstance3D")!=std::string::npos) {
        assert(link.overrideAll);
        for(const auto& material:scene.materials) if(material.id==link.material) {
            assert(material.albedo.x==0 && material.albedo.y==0 && material.albedo.z==0);++blackProjectorCaps;
        }
    }
    assert(blackProjectorCaps==2);
    std::cout<<"PASS: pointer clicks without controller focus, source filters and material overrides\n";
}
