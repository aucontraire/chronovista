import { useState } from "react";

import type { EdgeLayer } from "../../../api/graph";
import { ExplorePanel } from "../ExplorePanel";
import type { SpacingStep } from "../ConnectionGraph";
import { PANEL_STATE } from "./fixtures";

type PanelProps = React.ComponentProps<typeof ExplorePanel>;

/** The page owns the visible layers and the shared control (they live in the address); this stands in for it. */
export function StatefulPanel(
  props: Omit<PanelProps, "layers" | "onLayersChange" | "shared" | "onSharedChange" | "layout" | "onLayoutChange" | "spacing" | "onSpacingChange"> & { initialShared?: boolean },
) {
  const { initialShared = false, ...rest } = props;
  const [layers, setLayers] = useState<ReadonlySet<EdgeLayer>>(PANEL_STATE.layers);
  const [shared, setShared] = useState(initialShared);
  const [layout, setLayout] = useState<"force" | "band">("force");
  const [spacing, setSpacing] = useState<SpacingStep>("normal");
  return (
    <ExplorePanel {...rest} layers={layers} onLayersChange={setLayers} shared={shared} onSharedChange={setShared} layout={layout} onLayoutChange={setLayout} spacing={spacing} onSpacingChange={setSpacing} />
  );
}
