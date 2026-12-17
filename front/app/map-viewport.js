// @ts-check
import { h } from "preact";
import { useLayoutEffect, useRef } from "preact/hooks";

// Keep Pihka's marker, clustering and popup logic for both list and detail
// maps. Its MapView already resizes MapLibre when the container changes.
function MapViewport({ view, ...props }) {
    const ref = useRef(null);
    useLayoutEffect(() => {
        const box = ref.current;
        const measure = () => {
            // Document coordinates keep the height stable when scrolling.
            const top = box.getBoundingClientRect().top + window.scrollY;
            box.style.setProperty("--map-top", `${top}px`);
        };
        measure();
        const observer = new ResizeObserver(measure);
        for (const el of document.querySelectorAll(".ugent-header, .faceted-toolbar, .faceted-top-facets, .detail-view > .view-toggles"))
            observer.observe(el);
        window.addEventListener("resize", measure);
        return () => {
            observer.disconnect();
            window.removeEventListener("resize", measure);
        };
    }, []);
    return h("div", { ref, class: "map-viewport" }, h(view, props));
}

export function mapViewportPlugin(registry) {
    return {
        register(api) {
            for (const context of ["list", "detail"]) {
                const def = registry.get("view", "map", context);
                api.registerComponent({
                    ...def,
                    component: props => h(MapViewport, { ...props, view: def.component }),
                });
            }
        },
    };
}
