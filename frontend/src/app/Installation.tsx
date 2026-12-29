import { RouterProvider } from "react-router-dom";
import { QueryProvider } from "../providers/QueryProvider";
import { WebSocketProvider } from "../providers/WebSocketProvider";
import { router } from "./routes";

export default function Installation() {
  return (
    <QueryProvider>
      <WebSocketProvider>
        <RouterProvider router={router} />
      </WebSocketProvider>
    </QueryProvider>
  );
}
