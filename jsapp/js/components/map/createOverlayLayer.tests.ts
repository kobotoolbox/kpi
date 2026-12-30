import L from 'leaflet'
import { createOverlayLayer } from './createOverlayLayer'

function openPopupText(geoJson: GeoJSON.GeoJsonObject): string | undefined {
  const container = document.createElement('div')
  document.body.appendChild(container)
  const map = L.map(container).setView([0, 0], 2)
  const overlayLayer = createOverlayLayer(geoJson).addTo(map)

  let clicked: L.Layer | undefined
  overlayLayer.eachLayer(function findPoint(layer) {
    if (layer instanceof L.LayerGroup) {
      layer.eachLayer(findPoint)
    } else {
      clicked ??= layer
    }
  })
  clicked?.fire('click', { latlng: L.latLng(1, 2) }, true)

  const text = container.querySelector('.leaflet-popup-content')?.textContent ?? undefined
  map.remove()
  container.remove()
  return text
}

describe('createOverlayLayer', () => {
  it('should show the feature name in the popup of a single point', () => {
    const text = openPopupText({
      type: 'Feature',
      properties: { name: 'Well 1' },
      geometry: { type: 'Point', coordinates: [2, 1] },
    } as GeoJSON.Feature)
    chai.expect(text).to.equal('Well 1')
  })

  it('should show the feature name in the popup of a point inside a MultiPoint', () => {
    const text = openPopupText({
      type: 'Feature',
      properties: { name: 'Wells' },
      geometry: {
        type: 'MultiPoint',
        coordinates: [
          [2, 1],
          [3, 1],
        ],
      },
    } as GeoJSON.Feature)
    chai.expect(text).to.equal('Wells')
  })

  it('should show the feature name in the popup of a point inside a GeometryCollection', () => {
    const text = openPopupText({
      type: 'Feature',
      properties: { name: 'Site' },
      geometry: {
        type: 'GeometryCollection',
        geometries: [
          { type: 'Point', coordinates: [2, 1] },
          {
            type: 'LineString',
            coordinates: [
              [2, 1],
              [3, 1],
            ],
          },
        ],
      },
    } as GeoJSON.Feature)
    chai.expect(text).to.equal('Site')
  })

  it('should list the properties when a feature has no name', () => {
    const text = openPopupText({
      type: 'Feature',
      properties: { id: 7, kind: 'well' },
      geometry: { type: 'Point', coordinates: [2, 1] },
    } as GeoJSON.Feature)
    chai.expect(text).to.equal('id: 7\nkind: well')
  })
})
