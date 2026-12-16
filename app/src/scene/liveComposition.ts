import * as THREE from 'three'

export function buildLiveComposition(renderer: THREE.WebGLRenderer, warehouse: THREE.Scene, markers: THREE.Object3D) {
  const size = new THREE.Vector2()
  renderer.getDrawingBufferSize(size)
  const target = new THREE.WebGLRenderTarget(size.x, size.y, {
    type: THREE.HalfFloatType,
    depthTexture: new THREE.DepthTexture(size.x, size.y),
  })
  const geometry = new THREE.PlaneGeometry(2, 2)
  const material = new THREE.ShaderMaterial({
    depthFunc: THREE.AlwaysDepth,
    uniforms: {
      warehouseColor: { value: target.texture },
      warehouseDepth: { value: target.depthTexture },
    },
    vertexShader: `
      varying vec2 screenUV;
      void main() {
        screenUV = uv;
        gl_Position = vec4(position.xy, 0.0, 1.0);
      }
    `,
    fragmentShader: `
      uniform sampler2D warehouseColor;
      uniform sampler2D warehouseDepth;
      varying vec2 screenUV;
      void main() {
        gl_FragColor = texture2D(warehouseColor, screenUV);
        gl_FragDepth = texture2D(warehouseDepth, screenUV).r;
        #include <tonemapping_fragment>
        #include <colorspace_fragment>
      }
    `,
  })
  const composite = new THREE.Scene()
  const screen = new THREE.Mesh(geometry, material)
  screen.frustumCulled = false
  composite.add(screen)
  const markerScene = new THREE.Scene()
  markerScene.add(markers)
  let warehouseDirty = true

  return {
    render(camera: THREE.Camera, changed: boolean) {
      let drawCalls = 0
      if (changed || warehouseDirty) {
        renderer.setRenderTarget(target)
        renderer.render(warehouse, camera)
        drawCalls += renderer.info.render.calls
        renderer.setRenderTarget(null)
        warehouseDirty = false
      }
      renderer.render(composite, camera)
      drawCalls += renderer.info.render.calls
      markerScene.fog = warehouse.fog
      const autoClear = renderer.autoClear
      renderer.autoClear = false
      try {
        renderer.render(markerScene, camera)
        return drawCalls + renderer.info.render.calls
      } finally {
        renderer.autoClear = autoClear
      }
    },
    resize() {
      renderer.getDrawingBufferSize(size)
      target.setSize(size.x, size.y)
      warehouseDirty = true
    },
    dispose() {
      target.dispose()
      geometry.dispose()
      material.dispose()
    },
  }
}
