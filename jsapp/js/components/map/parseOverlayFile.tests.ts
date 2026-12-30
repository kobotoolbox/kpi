import { getOverlayFileType, parseOverlayFile } from './parseOverlayFile'

// The test environment's Blob has no text()
const blob = (content: string) => ({ text: async () => content }) as Blob

describe('getOverlayFileType', () => {
  it('should lowercase the extension', () => {
    chai.expect(getOverlayFileType('Roads.KML')).to.equal('kml')
    chai.expect(getOverlayFileType('data.points.CSV')).to.equal('csv')
  })
})

describe('parseOverlayFile', () => {
  it('should accept an uppercase type saved in layer metadata', async () => {
    const result = await parseOverlayFile(blob('lat,lon\n1,2'), 'CSV')
    chai.expect(result.type).to.equal('FeatureCollection')
  })

  it('should skip CSV rows without numeric coordinates', async () => {
    const csv = 'lat,lon\n1,2\nN/A,3\n4,\n5,6'
    const result = (await parseOverlayFile(blob(csv), 'csv')) as GeoJSON.FeatureCollection<GeoJSON.Point>
    chai.expect(result.features.map((feature) => feature.geometry.coordinates)).to.deep.equal([
      [2, 1],
      [6, 5],
    ])
  })

  for (const [description, csv] of [
    ['only invalid coordinates', 'lat,lon\nabc,def'],
    ['a header and no rows', 'lat,lon'],
  ]) {
    it(`should reject a CSV with ${description}`, async () => {
      let message = ''
      try {
        await parseOverlayFile(blob(csv), 'csv')
      } catch (err) {
        message = (err as Error).message
      }
      chai.expect(message).to.equal('No valid coordinates found')
    })
  }

  it('should reject a KML with only invalid coordinates', async () => {
    const kml = '<kml><Placemark><Point><coordinates>abc,def</coordinates></Point></Placemark></kml>'
    let message = ''
    try {
      await parseOverlayFile(blob(kml), 'kml')
    } catch (err) {
      message = (err as Error).message
    }
    chai.expect(message).to.equal('No valid coordinates found')
  })

  for (const [description, geoJson] of [
    ['no features', '{"type":"FeatureCollection","features":[]}'],
    ['only a null geometry', '{"type":"Feature","properties":{},"geometry":null}'],
    ['a polygon without coordinates', '{"type":"Polygon","coordinates":[]}'],
  ]) {
    it(`should reject a GeoJSON with ${description}`, async () => {
      let message = ''
      try {
        await parseOverlayFile(blob(geoJson), 'geojson')
      } catch (err) {
        message = (err as Error).message
      }
      chai.expect(message).to.equal('No valid coordinates found')
    })
  }

  for (const [description, geoJson] of [
    ['text that is not JSON', 'not json'],
    ['a FeatureCollection without features', '{"type":"FeatureCollection"}'],
    ['an unknown geometry type', '{"type":"Feature","properties":{},"geometry":{"type":"Nope"}}'],
    ['non-numeric coordinates', '{"type":"Point","coordinates":["a","b"]}'],
  ]) {
    it(`should reject ${description} as invalid GeoJSON`, async () => {
      let message = ''
      try {
        await parseOverlayFile(blob(geoJson), 'geojson')
      } catch (err) {
        message = (err as Error).message
      }
      chai.expect(message).to.equal('Invalid GeoJSON')
    })
  }

  it('should accept a GeoJSON with something to draw', async () => {
    const geoJson = '{"type":"Point","coordinates":[1,2]}'
    const result = await parseOverlayFile(blob(geoJson), 'geojson')
    chai.expect(result.type).to.equal('Point')
  })
})
