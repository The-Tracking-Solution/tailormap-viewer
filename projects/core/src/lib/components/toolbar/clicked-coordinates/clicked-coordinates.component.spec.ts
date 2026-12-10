import { ProjectionsHelper } from '@tailormap-viewer/map';
import { beforeAll, describe, test, expect } from 'vitest';
import { render, screen } from '@testing-library/angular';
import { ClickedCoordinatesComponent } from './clicked-coordinates.component';
import { CUSTOM_ELEMENTS_SCHEMA } from '@angular/core';
import { provideMockStore } from '@ngrx/store/testing';
import { getMapServiceMock } from '../../../test-helpers/map-service.mock';
import { selectMapSettings } from '../../../map/state/map.selectors';
import { getFullInitialAppState } from '../../../test-helpers/full-app-state.mock';
import { BehaviorSubject } from 'rxjs';
import { BaseComponentTypeEnum } from '@tailormap-viewer/api';
import { selectComponentsConfig, selectViewerLoadingState } from '../../../state/core.selectors';
import { LoadingStateEnum } from '@tailormap-viewer/shared';

beforeAll(() => {
  // eslint-disable-next-line max-len
  const rdDefinition = 'PROJCS["Amersfoort / RD New", GEOGCS["Amersfoort", DATUM["Amersfoort", SPHEROID["Bessel 1841", 6377397.155, 299.1528128, AUTHORITY["EPSG","7004"]], TOWGS84[565.2369, 50.0087, 465.658, -0.40685733032239757, 0.3507326765425626, -1.8703473836067956, 4.0812], AUTHORITY["EPSG","6289"]], PRIMEM["Greenwich", 0.0, AUTHORITY["EPSG","8901"]], UNIT["degree", 0.017453292519943295], AXIS["Geodetic latitude", NORTH], AXIS["Geodetic longitude", EAST], AUTHORITY["EPSG","4289"]], PROJECTION["Oblique_Stereographic", AUTHORITY["EPSG","9809"]], PARAMETER["central_meridian", 5.387638888888891], PARAMETER["latitude_of_origin", 52.15616055555556], PARAMETER["scale_factor", 0.9999079], PARAMETER["false_easting", 155000.0], PARAMETER["false_northing", 463000.0], UNIT["m", 1.0], AXIS["Easting", EAST], AXIS["Northing", NORTH], AUTHORITY["EPSG","28992"]]';
  ProjectionsHelper.initProjection('EPSG:28992', rdDefinition);
});

const rdMapSettings = {
  crs: {
    code: 'EPSG:28992',
    bounds: { minx: 482, miny: 306602, maxx: 284182, maxy: 637049 },
  },
  maxExtent: { minx: 482, miny: 306602, maxx: 284182, maxy: 637049 },
};

describe('ClickedCoordinatesComponent', () => {
  test('should render button', async () => {
    const mapServiceMock = getMapServiceMock();
    await render(ClickedCoordinatesComponent, {
      schemas: [CUSTOM_ELEMENTS_SCHEMA],
      imports: [],
      providers: [
        mapServiceMock.provider,
        provideMockStore({
          initialState: getFullInitialAppState(),
          selectors: [
            { selector: selectMapSettings, value: { crs: { code: 'EPSG:4326' }, maxExtent: { minx: -180, miny: -90, maxx: 180, maxy: 90 } } },
            { selector: selectComponentsConfig, value: [] },
            { selector: selectViewerLoadingState, value: LoadingStateEnum.LOADED },
          ],
        }),
      ],
    });
    expect(mapServiceMock.createTool$).toHaveBeenCalled();
    expect(screen.getByLabelText('Coordinate picker')).toBeInTheDocument();
  });

  test('keeps legacy rounded map coordinates when no display configuration exists', async () => {
    const mapClick$ = new BehaviorSubject<any>(null);
    const mapServiceMock = getMapServiceMock(
      () => ({ id: 'map-click', mapClick$ }),
      'EPSG:28992',
      { getRoundedCoordinates$: (coordinates: [number, number]) => new BehaviorSubject([ coordinates[0].toFixed(1), coordinates[1].toFixed(1) ]) },
    );

    await render(ClickedCoordinatesComponent, {
      schemas: [CUSTOM_ELEMENTS_SCHEMA],
      providers: [
        mapServiceMock.provider,
        provideMockStore({
          initialState: getFullInitialAppState(),
          selectors: [
            { selector: selectMapSettings, value: rdMapSettings },
            { selector: selectComponentsConfig, value: [] },
            { selector: selectViewerLoadingState, value: LoadingStateEnum.LOADED },
          ],
        }),
      ],
    });

    mapClick$.next({ mapCoordinates: [ 155000, 463000 ] });
    expect((screen.getByLabelText('X-coordinate') as HTMLInputElement).value).toBe('155000.0');
    expect((screen.getByLabelText('Y-coordinate') as HTMLInputElement).value).toBe('463000.0');
  });

  test('shows a clicked RD point as configured WGS84 decimal degrees', async () => {
    const mapClick$ = new BehaviorSubject<any>(null);
    const mapServiceMock = getMapServiceMock(
      () => ({ id: 'map-click', mapClick$ }),
      'EPSG:28992',
    );

    await render(ClickedCoordinatesComponent, {
      schemas: [CUSTOM_ELEMENTS_SCHEMA],
      providers: [
        mapServiceMock.provider,
        provideMockStore({
          initialState: getFullInitialAppState(),
          selectors: [
            { selector: selectMapSettings, value: rdMapSettings },
            {
              selector: selectComponentsConfig,
              value: [{
                type: BaseComponentTypeEnum.COORDINATE_PICKER,
                config: { enabled: true, projection: 'EPSG:4326', format: 'decimal-degrees' },
              }],
            },
            { selector: selectViewerLoadingState, value: LoadingStateEnum.LOADED },
          ],
        }),
      ],
    });

    mapClick$.next({ mapCoordinates: [ 155000, 463000 ] });
    const latitude = (screen.getByLabelText('Latitude') as HTMLInputElement).value;
    const longitude = (screen.getByLabelText('Longitude') as HTMLInputElement).value;

    expect(latitude).toMatch(/^52\.155\d{3}° N$/);
    expect(longitude).toMatch(/^5\.387\d{3}° E$/);
    expect(Math.abs(Number.parseFloat(latitude) - 52.15517)).toBeLessThan(0.00001);
    expect(Math.abs(Number.parseFloat(longitude) - 5.38720)).toBeLessThan(0.00001);
  });

  test('transforms configured WGS84 DDM input back to the map CRS before zooming', async () => {
    const mapServiceMock = getMapServiceMock(undefined, 'EPSG:28992');
    const rendered = await render(ClickedCoordinatesComponent, {
      schemas: [CUSTOM_ELEMENTS_SCHEMA],
      providers: [
        mapServiceMock.provider,
        provideMockStore({
          initialState: getFullInitialAppState(),
          selectors: [
            { selector: selectMapSettings, value: rdMapSettings },
            {
              selector: selectComponentsConfig,
              value: [{
                type: BaseComponentTypeEnum.COORDINATE_PICKER,
                config: { enabled: true, projection: 'EPSG:4326', format: 'degrees-decimal-minutes' },
              }],
            },
            { selector: selectViewerLoadingState, value: LoadingStateEnum.LOADED },
          ],
        }),
      ],
    });

    const component = rendered.fixture.componentInstance;
    component.coordinatesForm.patchValue({ x: "52° 09.310' N", y: "005° 23.232' E" });
    component.goTo();

    expect(mapServiceMock.mapService.zoomTo).toHaveBeenCalledTimes(1);
    const [ wkt, crs ] = mapServiceMock.mapService.zoomTo.mock.calls[0];
    expect(crs).toBe('EPSG:28992');
    const match = wkt.match(/^POINT\(([-0-9.]+) ([-0-9.]+)\)$/);
    expect(match).not.toBeNull();
    expect(Math.abs(Number(match?.[1]) - 155000)).toBeLessThan(2);
    expect(Math.abs(Number(match?.[2]) - 463000)).toBeLessThan(2);
  });

  test('rejects configured coordinates outside the application bounds', async () => {
    const mapServiceMock = getMapServiceMock(undefined, 'EPSG:28992');
    const rendered = await render(ClickedCoordinatesComponent, {
      schemas: [CUSTOM_ELEMENTS_SCHEMA],
      providers: [
        mapServiceMock.provider,
        provideMockStore({
          initialState: getFullInitialAppState(),
          selectors: [
            { selector: selectMapSettings, value: rdMapSettings },
            {
              selector: selectComponentsConfig,
              value: [{
                type: BaseComponentTypeEnum.COORDINATE_PICKER,
                config: { enabled: true, projection: 'EPSG:4326', format: 'decimal-degrees' },
              }],
            },
            { selector: selectViewerLoadingState, value: LoadingStateEnum.LOADED },
          ],
        }),
      ],
    });

    const component = rendered.fixture.componentInstance;
    component.coordinatesForm.patchValue({ x: '0° N', y: '0° E' });
    expect(component.coordinatesForm.invalid).toBe(true);
    component.goTo();
    expect(mapServiceMock.mapService.zoomTo).not.toHaveBeenCalled();
  });
});
