import { Circle, Polygon } from 'ol/geom.js';
import { fromCircle, fromExtent } from 'ol/geom/Polygon.js';
import { WKT } from 'ol/format.js';
import { WKTReader, WKTWriter } from 'jsts/org/locationtech/jts/io.js';
import { BufferOp } from 'jsts/org/locationtech/jts/operation/buffer.js';
import RelateOp from 'jsts/org/locationtech/jts/operation/relate/RelateOp.js';

import { DistanceOp } from 'jsts/org/locationtech/jts/operation/distance.js';
import { get as getProjection } from 'ol/proj.js';
import { MapViewDetailsModel, ProjectionCodesEnum } from '../models';
import { ProjectionsHelper } from './projections.helper';

export class GeometryHelper {

  /** Use RD metres for distances around the viewport in the Netherlands pilot. */
  public static createViewportClassifier(
    view: Pick<MapViewDetailsModel, 'extent' | 'viewport'>,
    projection: string,
    bufferMeters: number,
  ): ((wkt: string, sourceProjection?: string) => 'inside' | 'nearby' | undefined) | undefined {
    if (!view.extent?.every(Number.isFinite)) {
      return undefined;
    }
    const metric = ProjectionCodesEnum.RD;
    if (!getProjection(metric)) {
      // RD is required for metric distances in the Netherlands pilot,
      // including applications using a different map projection.
      // eslint-disable-next-line max-len
      const rdDefinition = 'PROJCS["Amersfoort / RD New", GEOGCS["Amersfoort", DATUM["Amersfoort", SPHEROID["Bessel 1841", 6377397.155, 299.1528128, AUTHORITY["EPSG","7004"]], TOWGS84[565.2369, 50.0087, 465.658, -0.40685733032239757, 0.3507326765425626, -1.8703473836067956, 4.0812], AUTHORITY["EPSG","6289"]], PRIMEM["Greenwich", 0.0, AUTHORITY["EPSG","8901"]], UNIT["degree", 0.017453292519943295], AXIS["Geodetic latitude", NORTH], AXIS["Geodetic longitude", EAST], AUTHORITY["EPSG","4289"]], PROJECTION["Oblique_Stereographic", AUTHORITY["EPSG","9809"]], PARAMETER["central_meridian", 5.387638888888891], PARAMETER["latitude_of_origin", 52.15616055555556], PARAMETER["scale_factor", 0.9999079], PARAMETER["false_easting", 155000.0], PARAMETER["false_northing", 463000.0], UNIT["m", 1.0], AXIS["Easting", EAST], AXIS["Northing", NORTH], AUTHORITY["EPSG","28992"]]';
      ProjectionsHelper.initProjection(metric, rdDefinition);
    }
    const wktFormat = new WKT();
    const reader = new WKTReader();
    const viewport = view.viewport;
    const polygon = viewport?.length === 4 ? new Polygon([[ ...viewport, viewport[0] ]]) : fromExtent(view.extent);
    let boundary;
    try {
      polygon.transform(projection, metric);
      if (!polygon.getExtent().every(Number.isFinite)) {
        return undefined;
      }
      boundary = reader.read(wktFormat.writeGeometry(polygon));
    } catch {
      return undefined;
    }
    return (wkt, sourceProjection) => {
      try {
        const geometry = wktFormat.readGeometry(wkt);
        geometry.transform(sourceProjection || projection, metric);
        if (!geometry.getExtent().every(Number.isFinite)) {
          return undefined;
        }
        const distance = DistanceOp.distance(boundary, reader.read(wktFormat.writeGeometry(geometry)));
        return distance === 0 ? 'inside' : distance <= bufferMeters ? 'nearby' : undefined;
      } catch {
        return undefined;
      }
    };
  }

  public static bufferWktGeometry(wktGeom: string, bufferDistance: number): string {
    const parsedGeom = new WKTReader().read(wktGeom);
    const bufferedGeom = BufferOp.bufferOp(parsedGeom, bufferDistance);
    return new WKTWriter().write(bufferedGeom);
  }

  /**
   *
   * @param circle in the internal format "CIRCLE(127845.9 459695.36 351.01)"
   * @param buffer distance
   */
  public static getCircleQueryWKT(circle: string, buffer?: number): string {
    const geom = circle.substring(7, circle.length - 1);
    const [ x, y, radius ] = geom.split(/\s+/);
    const bufferedRadius = parseFloat(radius) + (buffer || 0);
    const olCircle = new Circle([ parseFloat(x), parseFloat(y) ], bufferedRadius);
    const circlePolygon = fromCircle(olCircle);
    return new WKT().writeGeometry(circlePolygon);
  }

  /** Parsed tested geometries per owner (e.g. a feature) and WKT, so a predicate rebuilt per request does not parse them again. */
  private static parsedGeometries = new WeakMap<object, Map<string, ReturnType<WKTReader['read']> | null>>();

  /**
   * Builds a test that tells whether a WKT geometry intersects any of the given geometries.
   * The given geometries are parsed once, so the returned function is cheap to call for many features.
   * The extent of a tested geometry is checked before the exact intersection.
   * jsts prepared geometries are not used: in jsts 2.12 their constructors fail (PreparedPolygon calls super() without the geometry).
   * A tested geometry that cannot be parsed does not intersect.
   * Pass an immutable owner object (such as the feature) as cacheKey to parse its WKT only once across tests.
   *
   * @param geometries WKT geometries to test against, all in the same projection as the tested geometries
   */
  public static intersects(geometries: string[]): (wkt: string, cacheKey?: object) => boolean {
    const reader = new WKTReader();
    const parsed = geometries.map(geometry => reader.read(geometry));
    const extents = parsed.map(geometry => geometry.getEnvelopeInternal());
    return (wkt: string, cacheKey?: object) => {
      const geometry = GeometryHelper.readCached(reader, wkt, cacheKey);
      if (!geometry) {
        return false;
      }
      const extent = geometry.getEnvelopeInternal();
      return parsed.some((filterGeometry, idx) => extents[idx].intersects(extent) && RelateOp.intersects(filterGeometry, geometry));
    };
  }

  private static readCached(reader: WKTReader, wkt: string, cacheKey?: object): ReturnType<WKTReader['read']> | null {
    let cache = cacheKey ? GeometryHelper.parsedGeometries.get(cacheKey) : undefined;
    if (cacheKey && !cache) {
      cache = new Map();
      GeometryHelper.parsedGeometries.set(cacheKey, cache);
    }
    if (cache?.has(wkt)) {
      return cache.get(wkt);
    }
    let geometry = null;
    try {
      geometry = reader.read(wkt);
    } catch (_e) {
      geometry = null;
    }
    cache?.set(wkt, geometry);
    return geometry;
  }
}
