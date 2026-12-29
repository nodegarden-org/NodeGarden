import { useState } from "react";
import { useOutletContext } from "react-router-dom";
import type { GardenListItem } from "../../api/types";
import type { GardenHealthResponse } from "../../api/gardenHealth";
import type { WelcomeGardenPresentation } from "../../design-system/product/types";
import { recall, remember } from "../../hooks/useEntryState";
import { homeOrder } from "./homePresentation";
import { HomeCarousel } from "./HomeCarousel";

const memory = "home.garden";
const choose = (id: string) => remember(memory, id);

export function LivingHome({ gardens, health, list, current, firstReading }: {
  gardens: WelcomeGardenPresentation[];
  health: GardenHealthResponse;
  list?: GardenListItem[];
  current: boolean;
  firstReading: boolean;
}) {
  const { panelOpen, connected } = useOutletContext<{ panelOpen: boolean; connected: boolean }>();
  // Home owns this choice even when Journal opens another garden.
  const [initial] = useState(() => recall<string | undefined>(memory, undefined));
  return <HomeCarousel ranked={homeOrder(gardens, health)} initial={initial} current={current}
    autoplay={connected && !panelOpen} onChoose={choose}
    imageFor={id => list?.find(g => g.garden_id === id)?.image_id}
    greeting={firstReading ? "Good to have you here." : "Welcome back."} />;
}
