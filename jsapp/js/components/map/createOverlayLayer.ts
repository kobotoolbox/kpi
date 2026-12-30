import L from 'leaflet'
import { KOBO_COLORS } from '#/theme/kobo/colors'

// The map renders paths on canvas (`preferCanvas`), so these can't be styled with CSS classes.
const OVERLAY_POINT_STYLE: L.CircleMarkerOptions = {
  radius: 6,
  stroke: false,
  fillColor: KOBO_COLORS.gray[8],
  fillOpacity: 0.7,
}

export function buildOverlayFeaturePopup(properties: GeoJSON.GeoJsonProperties): HTMLElement {
  const fprops = properties ?? {}
  const name = fprops.name || fprops.title || fprops.NAME || fprops.TITLE
  const el = document.createElement('div')
  if (name) {
    el.textContent = String(name)
  } else {
    const pre = document.createElement('pre')
    pre.textContent = Object.entries(fprops)
      .map(([k, v]) => `${k}: ${v}`)
      .join('\n')
    el.appendChild(pre)
  }
  return el
}

export function createOverlayLayer(geoJson: GeoJSON.GeoJsonObject): L.GeoJSON {
  return L.geoJSON(geoJson, {
    pointToLayer: (_feature, latlng) => L.circleMarker(latlng, OVERLAY_POINT_STYLE),
    // Bound per feature because a multi-part feature's child layers don't carry its properties
    onEachFeature: (feature, featureLayer) => {
      featureLayer.bindPopup(() => buildOverlayFeaturePopup(feature.properties))
    },
  })
}
