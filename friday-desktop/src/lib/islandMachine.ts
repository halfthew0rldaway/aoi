/**
 * Deliberate, interruptible interaction state machine for Friday Island & Mascot.
 * Prevents hover flicker, accidental collapse while interacting, and invalid transitions.
 */

export type IslandState =
  | "hidden"
  | "collapsed"
  | "hovering"
  | "expanded"
  | "pinned"
  | "detaching_mascot"
  | "detached_mascot"
  | "chat_open"
  | "reconnecting";

export type IslandEvent =
  | { type: "POINTER_ENTER" }
  | { type: "HOVER_TIMER_FIRED" }
  | { type: "POINTER_LEAVE" }
  | { type: "COLLAPSE_TIMER_FIRED" }
  | { type: "TOGGLE_PIN" }
  | { type: "ESCAPE" }
  | { type: "BEGIN_DETACH" }
  | { type: "COMPLETE_DETACH" }
  | { type: "CANCEL_DETACH" }
  | { type: "RETURN_MASCOT" }
  | { type: "OPEN_CHAT" }
  | { type: "CLOSE_CHAT" }
  | { type: "HIDE" }
  | { type: "SHOW" }
  | { type: "DISCONNECTED" }
  | { type: "RECONNECTED" };

export function transitionIslandState(state: IslandState, event: IslandEvent): IslandState {
  switch (event.type) {
    case "HIDE":
      return "hidden";
    case "SHOW":
      return state === "hidden" ? "collapsed" : state;
    case "POINTER_ENTER":
      if (state === "collapsed" || state === "detached_mascot") return "hovering";
      return state;
    case "HOVER_TIMER_FIRED":
      if (state === "hovering") return "expanded";
      return state;
    case "POINTER_LEAVE":
      if (state === "hovering") return "collapsed";
      return state;
    case "COLLAPSE_TIMER_FIRED":
      if (state === "expanded") return "collapsed";
      return state;
    case "TOGGLE_PIN":
      if (state === "pinned") return "collapsed";
      return "pinned";
    case "ESCAPE":
      if (state === "pinned" || state === "expanded" || state === "hovering" || state === "chat_open") {
        return "collapsed";
      }
      return state;
    case "BEGIN_DETACH":
      return "detaching_mascot";
    case "COMPLETE_DETACH":
      return "detached_mascot";
    case "CANCEL_DETACH":
      return "expanded";
    case "RETURN_MASCOT":
      return state === "detached_mascot" ? "collapsed" : state;
    case "OPEN_CHAT":
      return "chat_open";
    case "CLOSE_CHAT":
      return "collapsed";
    case "DISCONNECTED":
      return "reconnecting";
    case "RECONNECTED":
      return state === "reconnecting" ? "collapsed" : state;
    default:
      return state;
  }
}

export function isIslandExpanded(state: IslandState): boolean {
  return state === "expanded" || state === "pinned" || state === "detaching_mascot" || state === "chat_open";
}
