import { kml as toGeoJsonKml } from '@tmcw/togeojson'
import JSZip from 'jszip'
import L from 'leaflet'
import Papa from 'papaparse'

export function getOverlayFileType(fileName: string): string | undefined {
  return fileName.split('.').pop()?.toLowerCase()
}

/** Throws if the file can't be displayed as a map layer. */
export async function parseOverlayFile(file: Blob, type: string | undefined): Promise<GeoJSON.GeoJsonObject> {
  // Layers uploaded earlier can have an uppercase type in their metadata
  switch (type?.toLowerCase()) {
    case 'kml':
      return parseKml(await file.text())
    case 'csv':
      return parseCsv(await file.text())
    case 'json':
    case 'geojson':
      return parseGeoJson(await file.text())
    case 'kmz': {
      // KMZ files are zipped KMLs
      let zip: JSZip
      try {
        zip = await JSZip.loadAsync(file)
      } catch (err) {
        console.error(err)
        throw new Error(t('Could not open KMZ file'))
      }
      // By convention, doc.kml is the main KML file, but if it doesn't exist, just take the first KML file
      const kmlFile = zip.file('doc.kml') ?? zip.file(/\.kml$/i)[0]
      const kmlContent = await kmlFile?.async('string')
      if (!kmlContent) {
        throw new Error(t('No KML file found in KMZ archive'))
      }
      return parseKml(kmlContent)
    }
    default:
      throw new Error(t('Unsupported overlay file type: ##type##').replace('##type##', String(type)))
  }
}

function parseKml(text: string): GeoJSON.GeoJsonObject {
  const dom = new DOMParser().parseFromString(text, 'text/xml')
  if (dom.getElementsByTagName('parsererror').length > 0) {
    throw new Error(t('Could not parse KML file'))
  }
  const result = toGeoJsonKml(dom)
  if (!result.features.length) {
    throw new Error(t('KML contained no features'))
  }
  // toGeoJson gives a placemark with unreadable coordinates a null geometry
  if (!result.features.some((feature) => feature.geometry)) {
    throw new Error(t('No valid coordinates found'))
  }
  return result as GeoJSON.GeoJsonObject
}

function parseCsv(text: string): GeoJSON.GeoJsonObject {
  const parsed = Papa.parse<Record<string, string>>(text, { header: true, skipEmptyLines: true })
  const latField = parsed.meta.fields?.find((f) => /^lat/i.test(f))
  const lonField = parsed.meta.fields?.find((f) => /^lo?n/i.test(f))
  if (!latField || !lonField) {
    throw new Error(t('No latitude/longitude columns found'))
  }
  const features = parsed.data.flatMap((row) => {
    const coordinates = [Number.parseFloat(row[lonField]), Number.parseFloat(row[latField])]
    // Leaflet throws on a NaN coordinate, which would break the whole layer
    if (!coordinates.every(Number.isFinite)) {
      return []
    }
    return [{ type: 'Feature', geometry: { type: 'Point', coordinates }, properties: row }]
  })
  if (!features.length) {
    throw new Error(t('No valid coordinates found'))
  }
  return { type: 'FeatureCollection', features } as GeoJSON.GeoJsonObject
}

function parseGeoJson(text: string): GeoJSON.GeoJsonObject {
  let geoJson: GeoJSON.GeoJsonObject
  let bounds: L.LatLngBounds
  // A full GeoJSON spec check freezes the page for on large files, so rely on Leaflet rejecting what it can't draw
  try {
    geoJson = JSON.parse(text) as GeoJSON.GeoJsonObject
    bounds = L.geoJSON(geoJson).getBounds()
  } catch (err) {
    console.error(err)
    throw new Error(t('Invalid GeoJSON'))
  }
  // Valid GeoJSON can still have nothing to draw, which leaves the layer without bounds
  if (!bounds.isValid()) {
    throw new Error(t('No valid coordinates found'))
  }
  return geoJson
}
