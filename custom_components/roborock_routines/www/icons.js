// Minimal robot-vacuum mark: separated shell, lidar ring and brush slot; legible at 24px.
export const ROUTINE_ICON_PATH =
  "M12 3a9 9 0 1 0 0 18a9 9 0 0 0 0-18Zm0 2a7 7 0 1 1 0 14a7 7 0 0 1 0-14ZM12 6a2.5 2.5 0 1 0 0 5a2.5 2.5 0 0 0 0-5Zm0 1.5a1 1 0 1 1 0 2a1 1 0 0 1 0-2ZM8.5 14.5h7a1 1 0 0 1 0 2h-7a1 1 0 0 1 0-2Z";
export async function getIcon(name) {
  return name === "routines"
    ? { path: ROUTINE_ICON_PATH, viewBox: "0 0 24 24" }
    : undefined;
}
export async function getIconList() {
  return [{ name: "routines" }];
}
window.customIcons = window.customIcons || {};
window.customIcons["roborock-routines"] = { getIcon, getIconList };
