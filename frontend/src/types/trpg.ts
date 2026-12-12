export type ThemeMode = 'dark' | 'light'

export type CheckDifficulty = 'regular' | 'hard' | 'extreme'

export type RollOutcome =
  | 'critical'
  | 'extreme'
  | 'hard'
  | 'regular'
  | 'fail'
  | 'fumble'

export type DiceCardKind = 'skill' | 'sanity' | 'combat_defense' | 'push_confirm'

export interface PendingDiceRequest {
  id: string
  kind: DiceCardKind
  title: string
  skillName: string
  skillValue: number
  difficulty: CheckDifficulty
  bonusPenalty: number // >0 bonus dice, <0 penalty dice
  reason: string
  mandatory?: boolean // Indicates KP considers this check necessary, still non-blocking
  allowLuck?: boolean
  allowPush?: boolean
  // For sanity check
  sanLossSuccess?: string
  sanLossFail?: string
  // For combat defense
  attackerName?: string
  attackerSuccessLevel?: CheckDifficulty | 'fail'
  attackerRoll?: number
  // For push confirm
  pushRiskWarning?: string
  // Optional default virtual teammate actor (e.g. face-to-face negotiation)
  defaultTeammateId?: string | null
  defaultTeammateName?: string | null
}

export interface DiceRollRecord {
  id: string
  kind: DiceCardKind
  skillName: string
  skillValue: number
  difficulty: CheckDifficulty
  rolled: number
  bonusPenalty: number
  tensCandidates?: number[]
  outcome: RollOutcome
  luckSpent?: number
  pushed?: boolean
  sanLost?: number
  madnessTriggered?: string
  combatChoice?: 'dodge' | 'fight_back'
  teammateId?: string | null
  actorName?: string | null
  assistMode?: 'none' | 'substitute' | 'assist' | null
  summary: string
}

export interface TeammateErrandStep {
  step: string
  skillName: string
  skillValue: number
  difficulty: CheckDifficulty
  bonusPenalty?: number
  rolled: number
  outcome: RollOutcome
  note?: string
}

export type TeammateRelationship = 'ally' | 'colleague' | 'stranger'

export interface TeammateMemoryNote {
  id: string
  time?: string
  text: string
}

export interface TeammateRecommendation {
  recommendedCount: number
  minPlayers?: number | null
  maxPlayers?: number | null
  reason: string
}

export interface TeammateOocMessage {
  id: string
  seq: number
  role: 'user' | 'teammate' | 'system'
  senderId: string
  senderName: string
  avatarTone: 'amber' | 'slate' | 'teal' | 'rose' | string
  actionKind: 'discuss' | 'directive' | 'proposal' | string
  content: string
  actionProposal: string
  attachedHandoutIds: string[]
  executed: boolean
  timestamp: string
}

export interface VirtualTeammate {
  id: string
  name: string
  occupation: string
  age: number
  era?: string
  residence?: string
  avatarTone: 'amber' | 'slate' | 'teal' | 'rose'
  personality: string
  specialty: string
  background: string
  relationship?: TeammateRelationship
  relationshipLabel?: string
  entryHook?: string
  sourceLabel?: string
  status: 'unmet' | 'following' | 'dispatched' | 'incapacitated'
  dispatchedTask?: {
    destination: string
    goal: string
    dispatchedAt: string
    expectedReturn?: string
  } | null
  pendingDirective?: string | null
  memoryNotes?: TeammateMemoryNote[]
  vitals: {
    hp: number
    hpMax: number
    mp: number
    mpMax: number
    san: number
    sanMax: number
    luck: number
    mov: number
  }
  characteristics: Record<'STR' | 'CON' | 'SIZ' | 'DEX' | 'APP' | 'INT' | 'POW' | 'EDU', number>
  skills: Array<{ name: string; value: number; category?: string }>
  gear: string[]
  madnessState: '清醒' | '临时疯狂' | '不定性疯狂' | '永久疯狂'
  rulesetIdentity?: Record<string, string>
  notes?: string
}

export type HandoutCategory = 'newspaper' | 'letter' | 'ledger' | 'sketch'

export interface LedgerData {
  sheetName: string
  columns: string[]
  rows: Array<{
    cells: string[]
    flagged?: boolean
    note?: string
  }>
}

export interface HandoutItem {
  id: string
  fileName: string
  title: string
  category: HandoutCategory
  acquiredAt: string
  summary: string
  masthead?: string
  dateline?: string
  byline?: string
  paragraphs?: string[]
  marginalia?: string
  sender?: string
  ledger?: LedgerData
  svgKey?: 'signal_station_map'
  svgMarkup?: string
  unread?: boolean
  possession?: 'held' | 'returned'
  possessionNote?: string
}

export interface AttachedHandoutRef {
  id: string
  title: string
  category: HandoutCategory
  fileName: string
}

export interface UndoStatus {
  allowed: boolean
  targetEntryId: string | null
  reason: string
}

export type StreamEntry =
  | {
      id: string
      type: 'kp_narration'
      timestamp: string
      content: string
      sceneTag?: string
    }
  | {
      id: string
      type: 'player_action'
      timestamp: string
      content: string
      attachedNotes?: PlayerNote[]
      attachedHandouts?: AttachedHandoutRef[]
      attachedCast?: {
        name: string
        cost: number
        useHpFallback?: boolean
        resourceLabel?: string
        resourceAfter?: number
        components?: string
      }
      attachedCompose?: {
        name: string
        cost: number
        components?: string
        checkSkill?: string
        difficulty?: 'regular' | 'hard' | 'extreme'
        difficultyLabel?: string
      }
      madnessMeta?: {
        slipped: boolean
        chosenText: string
        executedText: string
        symptomName: string
        madnessType?: string
        roundIndex: number
        totalRounds: number
      }
    }
  | {
      id: string
      type: 'npc_speech'
      timestamp: string
      npcId: string
      npcName: string
      npcRole: string
      avatarInitials: string
      avatarTone: 'amber' | 'slate' | 'teal' | 'rose'
      dialogue: string
      kpCue?: string
    }
  | {
      id: string
      type: 'dice_card'
      timestamp: string
      request: PendingDiceRequest
      status: 'pending' | 'resolved' | 'skipped'
      preview?: {
        rolled: number
        tens_candidates?: number[]
        outcome: RollOutcome
        luckCost: number | null
        sanFormula: string | null
        sanLossFixed: number | null
        combatChoice: 'dodge' | 'fight_back' | null
        teammateId?: string
        actorName?: string
        assistMode?: 'none' | 'substitute' | 'assist'
        currentLuck?: number
      }
      record?: DiceRollRecord
      skipNote?: string
    }
  | {
      id: string
      type: 'dice_result'
      timestamp: string
      record: DiceRollRecord
    }
  | {
      id: string
      type: 'handout_delivered'
      timestamp: string
      handoutId: string
      title: string
      fileName: string
      category: HandoutCategory
      summary: string
    }
  | {
      id: string
      type: 'system_divider'
      label: string
    }
  | {
      id: string
      type: 'act_divider'
      actNumber: number
      kind: 'act' | 'epilogue'
      label: string
      title: string
      inGameTime?: string
      location?: string
      weather?: string
      timestamp?: string
    }
  | {
      id: string
      type: 'tutorial_rule_tip'
      timestamp?: string
      topic: string
      content: string
    }
  | {
      id: string
      type: 'teammate_speech'
      timestamp: string
      teammateId: string
      teammateName: string
      teammateOccupation: string
      avatarTone: 'amber' | 'slate' | 'teal' | 'rose'
      action?: string | null
      dialogue: string
      intendedSkill?: string | null
      intendedGoal?: string | null
    }
  | {
      id: string
      type: 'teammate_advice'
      timestamp: string
      teammateId: string
      teammateName: string
      teammateOccupation: string
      avatarTone: 'amber' | 'slate' | 'teal' | 'rose'
      question?: string | null
      content: string
    }
  | {
      id: string
      type: 'teammate_errand_report'
      timestamp: string
      teammateId: string
      teammateName: string
      avatarTone: 'amber' | 'slate' | 'teal' | 'rose'
      destination: string
      goal?: string
      steps: TeammateErrandStep[]
      summary?: string
      deltas?: { hp: number; san: number; mp: number; luck: number }
    }

export interface ActRecord {
  id: string
  number: number
  kind: 'act' | 'epilogue'
  label: string
  title: string
  inGameTime?: string
  location?: string
  weather?: string
  day?: number
  turnIndex?: number
  legacy?: boolean
}

export interface InvestigatorSkill {
  name: string
  category: '调查' | '交涉' | '学术' | '行动' | '战斗'
  base: number
  value: number
  ticked?: boolean
}

export interface StashedItem {
  item: string
  location: string
  note?: string
}

export interface InvestigatorSheet {
  name: string
  occupation: string
  age: number
  era: string
  residence: string
  excelFileName: string
  characteristics: {
    STR: number
    CON: number
    SIZ: number
    DEX: number
    APP: number
    INT: number
    POW: number
    EDU: number
  }
  vitals: {
    hp: number
    hpMax: number
    mp: number
    mpMax: number
    san: number
    sanMax: number
    sanStartOfDay: number
    luck: number
    db: string
    build: number
    mov: number
  }
  madnessState: '清醒' | '临时疯狂' | '不定性疯狂'
  madnessNote?: string
  creditRating: number
  cash: string
  skills: InvestigatorSkill[]
  backstory: Array<{ label: string; value: string }>
  gear: string[]
  stashedGear?: StashedItem[]
  rulesetData?: InvestigatorRulesetData
}

export interface InvestigatorRulesetData {
  identity?: Record<string, string>
  extraResources?: Record<string, number | string>
  sections?: Record<string, unknown>
  cooldowns?: Record<string, string>
  slotSwapUnlocked?: Record<string, boolean>
}

export interface RulesetExternalDomain {
  kind: 'wiki' | 'module' | string
  id: string
  name: string
  domain: string
  url: string
  disclaimer?: string
}

export interface RulesetEra {
  id: string
  name: string
  summary?: string
  techLevel?: string
  namingStyle?: string
  forbiddenConcepts?: string[]
  promptAddon?: string
}

export interface RulesetCustomSection {
  id: string
  title: string
  kind: 'traits' | 'abilities' | 'status_modes' | 'key_value'
  when?: string
  fields?: string[]
  resourceKey?: string
  allowHpFallback?: boolean
  slotResourceKey?: string
  swapRestHours?: number
  modes?: Array<{ id: string; label: string; summary?: string }>
}

export interface RulesetRollModifier {
  id: string
  label: string
  trigger: 'after_roll' | 'on_push' | 'on_fumble'
  effect: 'upgrade_success_level' | 'bonus_dice' | 'invert_to_critical'
  maxOutcome?: RollOutcome
  value?: number
  cooldownGameHours?: number
  whenSectionHas?: {
    sectionId: string
    category?: string
    matchSkill?: boolean
    skillField?: string
  }
  when?: string
}

export interface RulesetComposerOption {
  id: string
  label: string
  cost: number
  tier?: 'basic' | 'advanced' | 'ultimate'
  rarity?: string
  group?: string
  exclusive?: boolean
  summary?: string
  isReduction?: boolean
}

export interface RulesetComposerPreset {
  id: string
  name: string
  summary?: string
  effect?: string
  selections: Record<string, string[]>
}

export interface RulesetModularComposer {
  id: string
  title: string
  targetSectionId: string
  when?: string
  minCost?: number
  maxReduction?: number
  checkSkill?: string
  knownIdentityKey?: string
  guide?: string
  presets?: RulesetComposerPreset[]
  dimensions: Array<{
    id: string
    label: string
    required?: boolean
    multi?: boolean
    options: RulesetComposerOption[]
  }>
}

export interface RulesetRemoteModuleSource {
  id: string
  name: string
  type: 'json_index' | 'http_search'
  indexUrl?: string
  searchUrlTemplate?: string
  disclaimer?: string
  downloadMode?: string
}

export interface RulesetSidebarBadge {
  type: 'resource' | 'status_mode' | 'trait_count' | 'ability_count'
  key?: string
  sectionId?: string
  label?: string
  when?: string
}

export interface RulesetTutorialTrack {
  id: string
  kind?: 'main' | 'addon'
  badge?: string
  title: string
  summary: string
  estimatedMinutes?: number
  era?: string
  location?: string
  chargenMode?: 'guided' | 'preset'
  hideModularComposer?: boolean
  checkpoints?: string[]
}

export interface RulesetTutorialConfig {
  enabled: boolean
  title: string
  summary: string
  estimatedMinutes?: number
  era?: string
  location?: string
  forceBeginnerMode?: boolean
  disableSheetImport?: boolean
  explainHiddenRolls?: boolean
  checkpoints?: string[]
  tracks?: RulesetTutorialTrack[]
}

export interface RulesetManifest {
  schemaVersion?: number
  id: string
  name: string
  shortName?: string
  version: string
  author?: string
  description?: string
  tags?: string[]
  engine?: string
  extends?: string | null
  builtin?: boolean
  locked?: boolean
  fromCampaignSnapshot?: boolean
  hasKnowledgeBase?: boolean
  hasExcelMapping?: boolean
  bundledScenarioCount?: number
  externalDomains?: RulesetExternalDomain[]
  externalConsentGranted?: boolean
  terminology?: {
    investigator?: string
    keeper?: string
    sanity?: string
    magicPoints?: string
    luck?: string
    hp?: string
    currency?: string
  }
  knowledge?: {
    dir?: string
    categories?: Array<{ id: string; label: string }>
    injectTocIntoPrompt?: boolean
  }
  worldgen?: {
    realEventMode?: 'direct' | 'adapt_to_setting' | 'disabled'
    defaultUseRealEventSearch?: boolean
    realEventAdaptPrompt?: string
    preferencePlaceholder?: string
    eras?: RulesetEra[]
    wikiSources?: Array<{
      id: string
      name: string
      type: string
      apiUrl: string
      usage?: string
      description?: string
      disclaimer?: string
    }>
  }
  sheet?: {
    identityFields?: Array<{
      key: string
      label: string
      placeholder?: string
      options?: string[]
      allowCustom?: boolean
    }>
    extraResources?: Array<{
      key: string
      label: string
      formula?: string
      default?: number | string
      when?: string
    }>
    customSections?: RulesetCustomSection[]
  }
  mechanics?: {
    enableMadnessBout?: boolean
    allowHpForMp?: boolean
    noPushSkills?: string[]
    rollModifiers?: RulesetRollModifier[]
    modularComposer?: RulesetModularComposer
  }
  moduleSources?: {
    inheritCoreSources?: boolean
    allowFreeGenerate?: boolean
    allowLocalUpload?: boolean
    bundledScenariosDir?: string
    remoteSources?: RulesetRemoteModuleSource[]
    forceWorldAdaptCoreSources?: boolean
    worldAdaptPrompt?: string
  }
  ui?: {
    showRulesTab?: boolean
    sidebarIdentityKeys?: string[]
    sidebarBadges?: RulesetSidebarBadge[]
  }
  tutorial?: RulesetTutorialConfig
}

export interface RulesetKbItem {
  category: string
  title: string
  tags: string
  content: string
  source: string
}

export interface PlayerNote {
  id: string
  quote: string
  comment: string
  source: string
  createdAt: string
}

export interface MapChatMessage {
  id: string
  role: 'user' | 'kp'
  timestamp: string
  content: string
}

export interface MadnessChoiceOption {
  id: string
  text: string
}

export interface MadnessBoutState {
  active: boolean
  madnessType: string
  symptomName: string
  symptomEffect?: string
  symptomCue?: string
  totalRounds: number
  remainingRounds: number
  roundIndex: number
  includeNearNormal?: boolean
  choiceSetId: string | null
  choices: MadnessChoiceOption[]
}

export interface KnownCharacter {
  id: string
  name: string
  role: string
  avatarInitials: string
  avatarTone: 'amber' | 'slate' | 'teal' | 'rose'
  metAt: string
  stance: string
  summary: string
  playerNote?: string
}

export interface KnownRelation {
  id: string
  fromId: string
  toId: string
  label: string
  tone?: 'neutral' | 'ally' | 'tension'
}

export interface CharacterBoard {
  characters: KnownCharacter[]
  relations: KnownRelation[]
}

export type MapNodeKind = 'hub' | 'building' | 'outdoor' | 'landmark' | 'hazard'
export type MapVisitStatus = 'current' | 'visited' | 'heard' | 'locked'
export type MapDirection = 'N' | 'NE' | 'E' | 'SE' | 'S' | 'SW' | 'W' | 'NW'
export type MapEdgeKind = 'road' | 'trail' | 'water' | 'locked' | 'passage'
export type MapDoorKind = 'door' | 'locked' | 'stairs' | 'passage'

export interface MapNode {
  id: string
  name: string
  kind: MapNodeKind
  status: MapVisitStatus
  summary: string
  playerNote?: string
  pos?: { x: number; y: number }
}

export interface MapEdge {
  id: string
  from: string
  to: string
  direction: MapDirection
  kind: MapEdgeKind
  label?: string
}

export interface MapIndoorRoom {
  id: string
  name: string
  col: number
  row: number
  w: number
  h: number
  status: MapVisitStatus
  summary: string
  playerNote?: string
}

export interface MapIndoorDoor {
  id: string
  from: string
  to: string
  kind: MapDoorKind
  label?: string
}

export interface MapIndoorFloor {
  floor: string
  title: string
  rooms: MapIndoorRoom[]
  doors: MapIndoorDoor[]
}

export interface MapIndoorBuilding {
  buildingId: string
  buildingName: string
  floors: MapIndoorFloor[]
}

export interface MapBoard {
  currentLocationId: string
  currentRoomId: string
  nodes: MapNode[]
  edges: MapEdge[]
  indoors: Record<string, MapIndoorBuilding>
}

export interface CampaignSummary {
  id: string
  title: string
  era: string
  location: string
  inGameTime: string
  weather: string
  realEventSeed?: string
  status: 'prequel' | 'active' | 'chargen' | 'archived'
  investigatorName: string
  currentAct?: ActRecord | null
  acts?: ActRecord[]
  kpDirective?: string
  difficultyMode?: 'classic' | 'beginner'
  moduleOrigin?:
    | 'original'
    | 'upload'
    | 'online_free'
    | 'cnmods'
    | 'ruleset_bundled'
    | 'ruleset_remote'
    | 'tutorial'
  moduleMode?: 'faithful' | 'reskin' | 'evolve' | ''
  sourceModuleTitle?: string
  shelved?: boolean
  chatLocked?: boolean
  rulesetId?: string
  rulesetName?: string
  rulesetShortName?: string
  rulesetEraId?: string
  tutorialMode?: boolean
  tutorialTrackId?: string
  allowTeammates?: boolean
  teammateSlots?: number
  teammateModelId?: string
  teammateModelTier?: 'flash_lite' | 'flash' | 'inherit'
}
