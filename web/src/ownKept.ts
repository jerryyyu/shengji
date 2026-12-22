// What the device keeps of a signed-in account for the tables it serves
// itself (offline, nearby): its companion's look and its table board.
import type { AuthUser } from "./auth";
import { forgetOwnBoard, rememberOwnBoard } from "./boards/own";
import { forgetOwnLook, rememberOwnLook } from "./companion/own";

export function rememberOwn(user: AuthUser): void {
  rememberOwnLook(user);
  rememberOwnBoard(user);
}

export function forgetOwn(): void {
  forgetOwnLook();
  forgetOwnBoard();
}
