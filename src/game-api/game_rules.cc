#include "shls/game_rules.h"

#include <algorithm>
#include <array>
#include <stdexcept>
#include <utility>

namespace mini_checkers {
namespace {

constexpr std::array<Cell, 4> kDirections = {{{-1, -1}, {-1, 1}, {1, -1}, {1, 1}}};

bool OnBoard(Cell cell) {
  return cell.row >= 0 && cell.row < 8 && cell.col >= 0 && cell.col < 8;
}

Cell Step(Cell cell, Cell direction) {
  return {cell.row + direction.row, cell.col + direction.col};
}

bool Owns(Side side, char piece) {
  return side == Side::kWhite ? piece == 'w' || piece == 'W'
                              : piece == 'b' || piece == 'B';
}

bool Captured(const Position& position, int index) {
  return std::find(position.captured.begin(), position.captured.end(), index) !=
         position.captured.end();
}

bool IsEmpty(const Position& position, Cell cell) {
  return OnBoard(cell) && position.board[CellIndex(cell)] == kEmptyCell;
}

void AppendQuietMoves(const Position& position, Cell from, Cell direction,
                      bool king, std::vector<Move>& moves) {
  if (!king && direction.row != (position.turn == Side::kWhite ? -1 : 1)) return;

  for (Cell to = Step(from, direction); IsEmpty(position, to);
       to = Step(to, direction)) {
    moves.push_back({from, to, -1});
    if (!king) break;
  }
}

void AppendCaptures(const Position& position, Cell from, Cell direction,
                    bool king, std::vector<Move>& moves) {
  Cell victim = Step(from, direction);
  while (king && IsEmpty(position, victim)) victim = Step(victim, direction);
  if (!OnBoard(victim)) return;

  const int victim_index = CellIndex(victim);
  if (!Owns(Opponent(position.turn), position.board[victim_index]) ||
      Captured(position, victim_index)) {
    return;
  }

  for (Cell to = Step(victim, direction); IsEmpty(position, to);
       to = Step(to, direction)) {
    moves.push_back({from, to, victim_index});
    if (!king) break;
  }
}

std::vector<Move> GenerateMoves(const Position& position, bool captures) {
  std::vector<Move> moves;
  constexpr int kCellCount = kBoardSize * kBoardSize;
  if (position.board.size() != kCellCount) return moves;
  for (int index = 0; index < kCellCount; ++index) {
    if (position.capture_from >= 0 && index != position.capture_from) continue;
    const char piece = position.board[index];
    if (!Owns(position.turn, piece) || Captured(position, index)) continue;
    const Cell from{index / kBoardSize, index % kBoardSize};
    const bool king = piece == kWhiteKing || piece == kBlackKing;
    for (Cell direction : kDirections) {
      if (captures) {
        AppendCaptures(position, from, direction, king, moves);
      } else {
        AppendQuietMoves(position, from, direction, king, moves);
      }
    }
  }
  return moves;
}

}  // namespace

std::string_view SideName(Side side) {
  return side == Side::kWhite ? "white" : "black";
}

std::optional<Side> ParseSide(std::string_view name) {
  if (name == "white") return Side::kWhite;
  if (name == "black") return Side::kBlack;
  return std::nullopt;
}

Side Opponent(Side side) {
  return side == Side::kWhite ? Side::kBlack : Side::kWhite;
}

int CellIndex(Cell cell) { return cell.row * 8 + cell.col; }

std::string InitialBoard() {
  std::string board(64, '.');
  for (int row = 0; row < 8; ++row) {
    for (int col = 0; col < 8; ++col) {
      if ((row + col) % 2 == 0) continue;
      if (row < 3) board[CellIndex({row, col})] = 'b';
      if (row > 4) board[CellIndex({row, col})] = 'w';
    }
  }
  return board;
}

std::vector<Move> LegalMoves(const Position& position) {
  auto captures = GenerateMoves(position, true);
  if (!captures.empty() || position.capture_from >= 0) return captures;
  return GenerateMoves(position, false);
}

namespace {

std::optional<std::string_view> FindMove(const Position& position, Cell from, Cell to,
                                        Move& result) {
  if (!OnBoard(from) || !OnBoard(to)) return "coordinates must be in the range 0-7";
  if (position.board.size() != 64) return "invalid board";
  if (!Owns(position.turn, position.board[CellIndex(from)]) ||
      Captured(position, CellIndex(from))) return "the source cell does not contain your piece";
  if (position.capture_from >= 0 && position.capture_from != CellIndex(from)) {
    return "continue capturing with the same piece";
  }
  if (position.board[CellIndex(to)] != '.') return "the target cell is not empty";
  const auto moves = LegalMoves(position);
  for (const auto& move : moves) {
    if (move.from == from && move.to == to) {
      result = move;
      return std::nullopt;
    }
  }
  if (!moves.empty() && moves.front().captured_cell >= 0) return "capture is mandatory";
  return "illegal move";
}

}  // namespace

std::optional<std::string_view> ValidateMove(const Position& position,
                                            Cell from, Cell to) {
  Move move;
  return FindMove(position, from, to, move);
}

void ClearCapturedPieces(Position& position) {
  for (int index : position.captured) position.board.at(index) = '.';
  position.captured.clear();
  position.capture_from = -1;
}

std::optional<std::string_view> TryApplyMove(Position position, Cell from, Cell to,
                                            MoveResult& result) {
  Move move;
  if (auto error = FindMove(position, from, to, move)) return error;

  const Side mover = position.turn;
  const char piece = position.board[CellIndex(from)];
  const bool promoted = (piece == 'w' && to.row == 0) || (piece == 'b' && to.row == 7);
  position.board[CellIndex(to)] = promoted ? (mover == Side::kWhite ? 'W' : 'B') : piece;
  position.board[CellIndex(from)] = '.';
  const int victim = move.captured_cell;
  if (victim >= 0) {
    position.captured.push_back(victim);
    position.capture_from = CellIndex(to);
    // Promotion is already applied: a man reaching the last rank continues
    // this same capture sequence with a flying king's rights.
    if (!LegalMoves(position).empty()) {
      result = {std::move(position), victim, promoted, std::nullopt};
      return std::nullopt;
    }
  }
  ClearCapturedPieces(position);
  position.turn = Opponent(mover);
  const auto winner = LegalMoves(position).empty() ? std::optional<Side>(mover) : std::nullopt;
  result = {std::move(position), victim, promoted, winner};
  return std::nullopt;
}

MoveResult ApplyMove(Position position, Cell from, Cell to) {
  MoveResult result;
  if (TryApplyMove(std::move(position), from, to, result)) {
    throw std::invalid_argument("illegal move");
  }
  return result;
}

}  // namespace mini_checkers
