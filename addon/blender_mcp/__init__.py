"""Blender add-on that lets a local MCP client inspect and edit the open scene."""

import bpy
from bpy.props import BoolProperty, IntProperty, StringProperty

from . import bridge

bl_info = {
    "name": "Blender MCP",
    "author": "albertshkhyan",
    "version": (0, 1, 0),
    "blender": (4, 2, 0),
    "location": "View3D > Sidebar > MCP",
    "description": "Listen on localhost so an MCP client can inspect and edit the open scene",
    "category": "Interface",
}


class BlenderMCPPreferences(bpy.types.AddonPreferences):
    bl_idname = __package__

    host: StringProperty(
        name="Host",
        description="Address to listen on. 127.0.0.1 accepts connections only from this computer",
        default=bridge.DEFAULT_HOST,
    )
    port: IntProperty(
        name="Port",
        description="TCP port. The MCP server must use the same port",
        default=bridge.DEFAULT_PORT,
        min=1024,
        max=65535,
    )
    auto_start: BoolProperty(
        name="Start With Blender",
        description="Listen for an MCP client when Blender opens",
        default=True,
    )
    allow_remote: BoolProperty(
        name="Allow Remote",
        description=(
            "Allow an address other than this computer. Anyone who can reach "
            "that address can run Python inside Blender"
        ),
        default=False,
    )

    def draw(self, _context):
        layout = self.layout
        layout.prop(self, "host")
        layout.prop(self, "port")
        layout.prop(self, "auto_start")
        layout.prop(self, "allow_remote")


class BLENDERMCP_OT_start(bpy.types.Operator):
    bl_idname = "blendermcp.start_server"
    bl_label = "Start Server"
    bl_description = "Listen for a local MCP client"

    def execute(self, context):
        if bridge.server_is_running():
            self.report({"INFO"}, "Blender MCP server is already running")
            return {"CANCELLED"}
        prefs = context.preferences.addons[__package__].preferences
        try:
            address = bridge.start_server(
                prefs.host,
                int(prefs.port),
                allow_remote=bool(prefs.allow_remote),
            )
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}
        self.report({"INFO"}, f"Blender MCP listening on {address}")
        return {"FINISHED"}


class BLENDERMCP_OT_stop(bpy.types.Operator):
    bl_idname = "blendermcp.stop_server"
    bl_label = "Stop Server"
    bl_description = "Stop listening for an MCP client"

    def execute(self, _context):
        bridge.stop_server()
        self.report({"INFO"}, "Blender MCP server stopped")
        return {"FINISHED"}


class BLENDERMCP_PT_panel(bpy.types.Panel):
    bl_label = "Blender MCP"
    bl_idname = "BLENDERMCP_PT_panel"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "MCP"

    def draw(self, context):
        layout = self.layout
        prefs = context.preferences.addons[__package__].preferences
        running = bridge.server_is_running()
        if running:
            layout.label(text=f"Listening on {bridge.server_address()}")
            layout.operator("blendermcp.stop_server", icon="CANCEL")
        else:
            layout.label(text="Server stopped")
            layout.operator("blendermcp.start_server", icon="PLAY")

        column = layout.column()
        column.enabled = not running
        column.prop(prefs, "host")
        column.prop(prefs, "port")
        column.prop(prefs, "auto_start")
        column.prop(prefs, "allow_remote")
        host = prefs.host.strip()
        if prefs.allow_remote and not bridge.is_loopback(host):
            layout.label(text="Remote clients can run Python", icon="ERROR")


classes = (
    BlenderMCPPreferences,
    BLENDERMCP_OT_start,
    BLENDERMCP_OT_stop,
    BLENDERMCP_PT_panel,
)


def _auto_start() -> None:
    addon = bpy.context.preferences.addons.get(__package__)
    if addon is None or bridge.server_is_running():
        return None
    prefs = addon.preferences
    if not prefs.auto_start:
        return None
    try:
        bridge.start_server(
            prefs.host,
            int(prefs.port),
            allow_remote=bool(prefs.allow_remote),
        )
    except Exception as exc:
        print(f"Blender MCP: auto-start failed: {exc}")
    return None


def register() -> None:
    for cls in classes:
        bpy.utils.register_class(cls)
    if not bpy.app.background:
        bpy.app.timers.register(_auto_start, first_interval=0.5)


def unregister() -> None:
    bridge.stop_server()
    for cls in reversed(classes):
        bpy.utils.unregister_class(cls)
