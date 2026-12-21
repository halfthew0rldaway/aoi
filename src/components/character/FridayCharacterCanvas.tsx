import * as React from "react";
import * as THREE from "three";
import { GLTFLoader } from "three/examples/jsm/loaders/GLTFLoader.js";

import { FRIDAY_SKINS } from "@/character/behaviorConfig";
import {
  fridayCharacterController,
  type FridayCharacterController,
} from "@/character/controller";
import type { CharacterClipName } from "@/character/expressions";
import { cn } from "@/lib/utils";

export interface FridayCharacterCanvasProps {
  controller?: FridayCharacterController;
  glbUrl?: string;
  fallbackUrl?: string;
  className?: string;
  interactive?: boolean;
  paused?: boolean;
  /** When true, canvas is purely visual and click-through (parent provides tight silhouette hitbox). */
  passThrough?: boolean;
  /** Apply alpha-channel silhouette drop-shadow so Friday separates cleanly over light and dark UI. */
  silhouetteShadow?: boolean;
  /** Visual shadow treatment ("memphis" = crisp hard-offset ink shadow; "soft" = studio diffused shadow). */
  shadowVariant?: "soft" | "memphis";
  onClickCharacter?: () => void;
}

function hasWebGLSupport(): boolean {
  if (typeof window === "undefined" || typeof document === "undefined") return false;
  try {
    const c = document.createElement("canvas");
    return Boolean(c.getContext("webgl2") || c.getContext("webgl"));
  } catch {
    return false;
  }
}

export function FridayCharacterCanvas({
  controller = fridayCharacterController,
  glbUrl = FRIDAY_SKINS.memphis.glbUrl,
  fallbackUrl = FRIDAY_SKINS.memphis.fallbackUrl,
  className,
  interactive = true,
  paused = false,
  passThrough = false,
  silhouetteShadow = true,
  shadowVariant = "soft",
  onClickCharacter,
}: FridayCharacterCanvasProps) {
  const hostRef = React.useRef<HTMLDivElement | null>(null);
  const [fallbackMode, setFallbackMode] = React.useState<boolean>(() => !hasWebGLSupport());
  const [loaded, setLoaded] = React.useState<boolean>(false);
  const pausedRef = React.useRef(paused);
  pausedRef.current = paused;

  React.useEffect(() => {
    setLoaded(false);
    setFallbackMode(!hasWebGLSupport());
  }, [glbUrl]);

  React.useEffect(() => {
    if (fallbackMode || !hostRef.current) return;
    const container = hostRef.current;

    let renderer: THREE.WebGLRenderer | null = null;
    try {
      renderer = new THREE.WebGLRenderer({
        antialias: true,
        alpha: true,
        powerPreference: "high-performance",
      });
    } catch {
      setFallbackMode(true);
      return;
    }

    // Supersample at >=2x pixel ratio so thin bezel/optic edges stay crisp HD even on 1x monitors
    const computePixelRatio = () => Math.min(Math.max(window.devicePixelRatio || 1, 2), 3);
    renderer.setPixelRatio(computePixelRatio());
    renderer.outputColorSpace = THREE.SRGBColorSpace;
    renderer.toneMapping = THREE.ACESFilmicToneMapping;
    renderer.toneMappingExposure = 1.06;
    renderer.setClearColor(0x000000, 0);

    const canvas = renderer.domElement;
    canvas.style.width = "100%";
    canvas.style.height = "100%";
    canvas.style.display = "block";
    canvas.style.background = "transparent";
    canvas.style.pointerEvents = "none";
    // Keep canvas filter-free so Chromium never downsamples HiDPI WebGL into a 1x bitmap
    container.appendChild(canvas);

    const onContextLost = (ev: Event) => {
      ev.preventDefault();
      setFallbackMode(true);
    };
    canvas.addEventListener("webglcontextlost", onContextLost);

    const scene = new THREE.Scene();
    const camera = new THREE.PerspectiveCamera(34, 1, 0.1, 40);
    camera.position.set(0, 0.08, 5.55);
    camera.lookAt(0, 0.02, 0);

    // Editorial 3-point studio lights + cobalt rim matching Blender pipeline
    const ambient = new THREE.HemisphereLight(0xf3f6ff, 0x1e2230, 0.95);
    const key = new THREE.DirectionalLight(0xfff7ed, 1.55);
    key.position.set(2.6, 2.8, 3.6);
    const fill = new THREE.DirectionalLight(0xdbeafe, 0.72);
    fill.position.set(-3.0, 1.2, 2.5);
    const rim = new THREE.DirectionalLight(0x60a5fa, 1.25);
    rim.position.set(0.4, 2.4, -3.2);
    scene.add(ambient, key, fill, rim);

    let rootGroup: THREE.Object3D | null = null;
    let headObj: THREE.Object3D | null = null;
    let antennaObj: THREE.Object3D | null = null;
    let eyeL: THREE.Object3D | null = null;
    let eyeR: THREE.Object3D | null = null;
    let eyeCoreL: THREE.Object3D | null = null;
    let eyeCoreR: THREE.Object3D | null = null;
    let mixer: THREE.AnimationMixer | null = null;
    const clipActions = new Map<string, THREE.AnimationAction>();
    let activeClipName: CharacterClipName | null = null;
    const morphMeshes = new Map<string, THREE.Mesh>();
    const baseHeadPos = new THREE.Vector3();
    const baseHeadRot = new THREE.Euler();
    const baseAntennaRot = new THREE.Euler();
    const baseEyeLPos = new THREE.Vector3();
    const baseEyeRPos = new THREE.Vector3();
    const baseEyeCoreLPos = new THREE.Vector3();
    const baseEyeCoreRPos = new THREE.Vector3();

    const syncSize = () => {
      if (!renderer) return;
      const w = Math.max(1, container.clientWidth);
      const h = Math.max(1, container.clientHeight);
      renderer.setPixelRatio(computePixelRatio());
      camera.aspect = w / h;
      camera.updateProjectionMatrix();
      renderer.setSize(w, h, false);
    };
    syncSize();

    const resizeObserver =
      typeof ResizeObserver !== "undefined" ? new ResizeObserver(() => syncSize()) : null;
    resizeObserver?.observe(container);

    let disposed = false;
    const loader = new GLTFLoader();
    loader.load(
      glbUrl,
      (gltf) => {
        if (disposed) return;
        rootGroup = gltf.scene;
        scene.add(rootGroup);

        rootGroup.traverse((obj) => {
          if (obj.name === "Friday_Head") {
            headObj = obj;
            baseHeadPos.copy(obj.position);
            baseHeadRot.copy(obj.rotation);
          } else if (obj.name === "Antenna_Fin") {
            antennaObj = obj;
            baseAntennaRot.copy(obj.rotation);
          } else if (obj.name === "Eye_L") {
            eyeL = obj;
            baseEyeLPos.copy(obj.position);
          } else if (obj.name === "Eye_R") {
            eyeR = obj;
            baseEyeRPos.copy(obj.position);
          } else if (obj.name === "EyeCore_L") {
            eyeCoreL = obj;
            baseEyeCoreLPos.copy(obj.position);
          } else if (obj.name === "EyeCore_R") {
            eyeCoreR = obj;
            baseEyeCoreRPos.copy(obj.position);
          }
          if ((obj as THREE.Mesh).isMesh) {
            const mesh = obj as THREE.Mesh;
            if (mesh.morphTargetDictionary && mesh.morphTargetInfluences) {
              morphMeshes.set(mesh.name, mesh);
            }
            const maxAniso = Math.min(8, renderer?.capabilities.getMaxAnisotropy() ?? 1);
            const mats = Array.isArray(mesh.material) ? mesh.material : [mesh.material];
            for (const mat of mats) {
              const std = mat as THREE.MeshStandardMaterial | null;
              if (!std) continue;
              for (const tex of [std.map, std.emissiveMap, std.roughnessMap, std.metalnessMap, std.normalMap]) {
                if (tex) {
                  tex.anisotropy = maxAniso;
                  tex.minFilter = THREE.LinearMipmapLinearFilter;
                  tex.magFilter = THREE.LinearFilter;
                  tex.needsUpdate = true;
                }
              }
            }
          }
        });

        if (gltf.animations && gltf.animations.length > 0) {
          mixer = new THREE.AnimationMixer(rootGroup);
          for (const clip of gltf.animations) {
            const action = mixer.clipAction(clip);
            clipActions.set(clip.name, action);
          }
        }
        setLoaded(true);
      },
      undefined,
      () => {
        if (!disposed) setFallbackMode(true);
      },
    );

    let rafId = 0;
    let lastTime = performance.now();

    const animate = (now: number) => {
      rafId = window.requestAnimationFrame(animate);
      if (disposed || pausedRef.current || document.visibilityState === "hidden" || !renderer) {
        lastTime = now;
        return;
      }
      const dt = Math.min(0.08, Math.max(0.001, (now - lastTime) / 1000));
      lastTime = now;

      const pose = controller.step(dt);

      if (mixer) {
        if (pose.clip !== activeClipName) {
          const nextAction = clipActions.get(pose.clip);
          const prevAction = activeClipName ? clipActions.get(activeClipName) : undefined;
          if (nextAction) {
            nextAction.reset().play();
            if (prevAction && prevAction !== nextAction) {
              prevAction.crossFadeTo(nextAction, 0.28, true);
            }
          }
          activeClipName = pose.clip;
        }
        mixer.update(dt);
      }

      // Apply composable morph targets (mirror Eye_L/R optical morphs onto EyeCore_L/R in lockstep)
      for (const [meshName, mesh] of morphMeshes.entries()) {
        const dict = mesh.morphTargetDictionary;
        const inf = mesh.morphTargetInfluences;
        if (!dict || !inf) continue;
        const lookupName =
          meshName === "EyeCore_L"
            ? "Eye_L"
            : meshName === "EyeCore_R"
              ? "Eye_R"
              : meshName;
        for (const [shapeName, idx] of Object.entries(dict)) {
          if (meshName.startsWith("CheekBlush_")) {
            if (shapeName === "blush") inf[idx] = pose.blush;
            else if (shapeName === "hide") inf[idx] = Math.max(0, 0.88 * (1 - pose.blush));
          } else {
            inf[idx] = pose.morphs[`${lookupName}:${shapeName}`] ?? 0;
          }
        }
      }

      // Slide capsule optical eyes along curved visor (glTF: X=horiz, Y=vert, Z=depth)
      // + subtle inner lens core parallax for unmistakable optical gaze tracking
      const gx = Math.max(-0.108, Math.min(0.108, pose.eyeGaze[0] * 0.28));
      const gy = Math.max(-0.074, Math.min(0.074, pose.eyeGaze[1] * 0.24));
      const gzCurve = -Math.min(0.016, (gx * gx + gy * gy) * 1.25);
      if (eyeL) {
        eyeL.position.set(baseEyeLPos.x + gx, baseEyeLPos.y + gy, baseEyeLPos.z + gzCurve);
      }
      if (eyeR) {
        eyeR.position.set(baseEyeRPos.x + gx, baseEyeRPos.y + gy, baseEyeRPos.z + gzCurve);
      }
      if (eyeCoreL) {
        eyeCoreL.position.set(
          baseEyeCoreLPos.x + gx * 0.38,
          baseEyeCoreLPos.y + gy * 0.36,
          baseEyeCoreLPos.z,
        );
      }
      if (eyeCoreR) {
        eyeCoreR.position.set(
          baseEyeCoreRPos.x + gx * 0.38,
          baseEyeCoreRPos.y + gy * 0.36,
          baseEyeCoreRPos.z,
        );
      }
      if (antennaObj) {
        const moodTilt =
          pose.state === "sleepy" || pose.state === "offline"
            ? 0.28
            : pose.state === "excited" || pose.state === "celebrating" || pose.state === "curious"
              ? -0.16
              : 0;
        antennaObj.rotation.set(
          baseAntennaRot.x + moodTilt,
          baseAntennaRot.y,
          baseAntennaRot.z + pose.breathY * 2.4,
        );
      }
      if (headObj && !mixer) {
        headObj.position.set(
          baseHeadPos.x + pose.driftX + pose.seqOffset[0],
          baseHeadPos.y + pose.breathY + pose.seqOffset[1],
          baseHeadPos.z + pose.seqOffset[2],
        );
        headObj.rotation.set(
          baseHeadRot.x + pose.headOffset[0],
          baseHeadRot.y + pose.headOffset[1],
          baseHeadRot.z + pose.headOffset[2] + pose.swayRoll,
        );
        headObj.scale.set(pose.seqScale[0], pose.seqScale[1], pose.seqScale[0]);
      } else if (rootGroup) {
        rootGroup.position.set(
          pose.driftX + pose.seqOffset[0],
          pose.breathY + pose.seqOffset[1],
          pose.seqOffset[2],
        );
        rootGroup.rotation.set(
          pose.headOffset[0] * 0.65,
          pose.headOffset[1] * 0.85,
          pose.headOffset[2] * 0.65 + pose.swayRoll,
        );
        rootGroup.scale.set(pose.seqScale[0], pose.seqScale[1], pose.seqScale[0]);
      }

      renderer.render(scene, camera);
    };

    rafId = window.requestAnimationFrame(animate);

    return () => {
      disposed = true;
      window.cancelAnimationFrame(rafId);
      resizeObserver?.disconnect();
      canvas.removeEventListener("webglcontextlost", onContextLost);
      mixer?.stopAllAction();
      scene.traverse((obj) => {
        const mesh = obj as THREE.Mesh;
        if (mesh.isMesh) {
          mesh.geometry?.dispose();
          if (Array.isArray(mesh.material)) {
            mesh.material.forEach((m) => m.dispose());
          } else {
            mesh.material?.dispose();
          }
        }
      });
      renderer?.dispose();
      if (canvas.parentElement === container) {
        container.removeChild(canvas);
      }
    };
  }, [controller, fallbackMode, glbUrl]);

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!interactive || !hostRef.current) return;
    const rect = hostRef.current.getBoundingClientRect();
    const nx = ((e.clientX - rect.left) / Math.max(1, rect.width)) * 2 - 1;
    const ny = -(((e.clientY - rect.top) / Math.max(1, rect.height)) * 2 - 1);
    controller.setPointer(nx, ny);
  };

  const handlePointerLeave = () => {
    if (interactive) controller.setPointer(0, 0);
  };

  const handleClick = () => {
    if (!interactive) return;
    controller.handleUserClick();
    onClickCharacter?.();
  };

  const selfInteractive = interactive && !passThrough;

  return (
    <div
      ref={hostRef}
      role={selfInteractive ? "button" : undefined}
      tabIndex={selfInteractive ? 0 : undefined}
      aria-label={selfInteractive ? "Friday animated companion" : undefined}
      onPointerMove={selfInteractive ? handlePointerMove : undefined}
      onPointerLeave={selfInteractive ? handlePointerLeave : undefined}
      onClick={selfInteractive ? handleClick : undefined}
      onKeyDown={
        selfInteractive
          ? (e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                handleClick();
              }
            }
          : undefined
      }
      className={cn(
        "relative select-none bg-transparent",
        passThrough && "pointer-events-none",
        selfInteractive && "cursor-pointer focus:outline-none focus-visible:ring-2 focus-visible:ring-[var(--accent-signal)]",
        className,
      )}
    >
      {silhouetteShadow && (
        <div
          aria-hidden="true"
          className={cn(
            "pointer-events-none absolute inset-x-[20%] bottom-[13%] h-[11%] rounded-full",
            shadowVariant === "memphis"
              ? "bg-black/45 blur-md"
              : "bg-black/38 blur-md",
          )}
        />
      )}
      {(fallbackMode || !loaded) && (
        <img
          src={fallbackUrl}
          alt="Friday companion"
          draggable={false}
          className={cn(
            "pointer-events-none absolute inset-0 h-full w-full object-contain transition-opacity duration-300",
            !fallbackMode && loaded ? "opacity-0" : "opacity-100",
          )}
        />
      )}
    </div>
  );
}

export default FridayCharacterCanvas;
