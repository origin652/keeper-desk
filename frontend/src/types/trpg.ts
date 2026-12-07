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
  summary: string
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
  moduleOrigin?: 'original' | 'upload' | 'online_free' | 'cnmods'
  moduleMode?: 'faithful' | 'reskin' | 'evolve' | ''
  sourceModuleTitle?: string
  shelved?: boolean
}
