import { lazy, Suspense } from "react";
import { exploring } from "./entry";

const Entry = exploring
  ? lazy(() => import("../features/explore/Explore"))
  : lazy(() => import("./Installation"));

export default function App() {
  return <Suspense fallback={null}><Entry /></Suspense>;
}
