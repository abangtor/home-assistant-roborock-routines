// Original vector mark: robot vacuum, completed step, and recurring-routine arrow.
export const ROUTINE_ICON_PATH =
  "M5 7.3A9.5 9.5 0 0 1 20 5l2-2v6h-6l2.5-2.5A7.5 7.5 0 0 0 6.6 8.5ZM12 7a7 7 0 1 0 0 14a7 7 0 0 0 0-14Zm0 2a5 5 0 1 1 0 10a5 5 0 0 1 0-10Zm0 1a1.3 1.3 0 1 0 0 2.6a1.3 1.3 0 0 0 0-2.6Zm-3.5 4.7 2 2 4-4 1.2 1.2-5.2 5.2-3.2-3.2Z";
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
